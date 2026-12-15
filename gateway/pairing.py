"""Issue short-lived pairing links from the paired computer."""
import argparse
from contextlib import closing
import hashlib
from html import escape
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import time
from urllib.parse import urlsplit
import webbrowser

LIFETIME = 600


def private_origin(value):
    parts = urlsplit(value)
    if (parts.scheme != 'https' or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.path not in ('', '/') or parts.query or parts.fragment
            or not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)*\.ts\.net', parts.hostname)):
        raise ValueError('Use the private Tailscale HTTPS address.')
    port = parts.port
    return 'https://' + parts.hostname + (f':{port}' if port and port != 443 else '')


def issue(state, origin):
    origin = private_origin(origin)
    ticket = secrets.token_urlsafe(32)
    expires = int(time.time()) + LIFETIME
    file = state / 'pairing.sqlite'
    with closing(sqlite3.connect(file)) as db, db:
        file.chmod(0o600)
        db.execute('CREATE TABLE IF NOT EXISTS pairing (id INTEGER PRIMARY KEY, digest TEXT, origin TEXT, expires INTEGER)')
        db.execute('CREATE TABLE IF NOT EXISTS devices (digest TEXT PRIMARY KEY)')
        db.execute('INSERT OR REPLACE INTO pairing VALUES (1, ?, ?, ?)',
                   (hashlib.sha256(ticket.encode()).hexdigest(), origin, expires))
    return origin + '/pair#' + ticket, expires


def redeem(state, ticket, origin=None):
    if not isinstance(ticket, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', ticket):
        return None
    file = state / 'pairing.sqlite'
    if not file.is_file():
        return None
    with closing(sqlite3.connect(file)) as db, db:
        result = db.execute('DELETE FROM pairing WHERE id=1 AND digest=? AND expires>? AND (? IS NULL OR origin=?)',
                            (hashlib.sha256(ticket.encode()).hexdigest(), int(time.time()), origin, origin))
        if result.rowcount != 1:
            return None
        credential = secrets.token_urlsafe(32)
        db.execute('INSERT INTO devices VALUES (?)', (hashlib.sha256(credential.encode()).hexdigest(),))
        return credential


def paired_device(state, bearer):
    if not re.fullmatch(rb'Bearer [a-zA-Z0-9_-]{43}', bearer):
        return False
    file = state / 'pairing.sqlite'
    if not file.is_file():
        return False
    with closing(sqlite3.connect(file.as_uri() + '?mode=ro', uri=True)) as db:
        return db.execute('SELECT 1 FROM devices WHERE digest=?',
                          (hashlib.sha256(bearer[7:]).hexdigest(),)).fetchone() is not None


def list_devices(state):
    file = state / 'pairing.sqlite'
    if not file.is_file():
        return []
    with closing(sqlite3.connect(file.as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT digest FROM devices ORDER BY digest').fetchall()
        return [row[0][:12] for row in rows]


def revoke_device(state, selector):
    file = state / 'pairing.sqlite'
    if not file.is_file():
        return 0
    if selector != 'all' and not re.fullmatch(r'[0-9a-f]{6,64}', selector):
        raise ValueError('Provide a hex device prefix (6+ chars) or "all".')
    with closing(sqlite3.connect(file)) as db, db:
        if selector == 'all':
            return db.execute('DELETE FROM devices').rowcount
        matches = db.execute('SELECT digest FROM devices WHERE digest LIKE ?', (selector + '%',)).fetchall()
        if len(matches) > 1:
            raise ValueError('Prefix matches multiple devices; provide more characters.')
        if not matches:
            return 0
        return db.execute('DELETE FROM devices WHERE digest=?', (matches[0][0],)).rowcount


def tailscale_origin():
    executable = shutil.which('tailscale') or '/mnt/c/Program Files/Tailscale/tailscale.exe'
    output = subprocess.check_output([executable, 'serve', 'status', '--json'], timeout=12)
    settings = json.loads(output.decode('utf-8-sig'))
    options = [private_origin('https://' + host) for host, site in (settings.get('Web') or {}).items()
               if site.get('Handlers', {}).get('/', {}).get('Proxy', '').rstrip('/') == 'http://127.0.0.1:8794'
               and not (settings.get('AllowFunnel') or {}).get(host)]
    if len(options) != 1:
        raise ValueError('Could not find one private Tailscale Serve route for M.A.T.T. on port 8794.')
    return options[0]


def show_qr(state, origin, open_browser=True):
    import segno
    import io
    import base64

    link, expires = issue(state, origin)
    image = io.BytesIO()
    segno.make_qr(link, error='m').save(image, kind='png', scale=8, border=4)
    png = base64.b64encode(image.getvalue()).decode('ascii')
    template = Path(__file__).with_name('pair-computer.html').read_text()
    page = state / 'pair-computer.html'
    temp = state / ('pair-' + secrets.token_hex(8) + '.tmp')
    try:
        temp.write_text(template.replace('{IMAGE}', png).replace('{ORIGIN}', escape(origin))
                        .replace('{EXPIRES}', str(expires * 1000)))
        temp.replace(page)
    finally:
        temp.unlink(missing_ok=True)
    if not open_browser:
        return page
    if shutil.which('wslpath') and shutil.which('powershell.exe'):
        path = subprocess.check_output(['wslpath', '-w', str(page)], text=True).strip()
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                        "Start-Process -FilePath '" + path.replace("'", "''") + "'"], check=True, timeout=20)
    else:
        webbrowser.open(page.as_uri())
    return page


def main():
    from .server import state_directory
    parser = argparse.ArgumentParser(description='Open a private pairing QR or manage paired devices.')
    parser.add_argument('--address', help='Private HTTPS URL when automatic Tailscale detection is unavailable')
    parser.add_argument('--no-open', action='store_true', help='Create the private page for the Windows launcher')
    parser.add_argument('--list-devices', action='store_true', help='List paired device ID prefixes')
    parser.add_argument('--revoke-device', metavar='PREFIX|all', help='Revoke a paired device by prefix, or "all"')
    args = parser.parse_args()
    state = state_directory(Path.home()).resolve()
    if not (state / 'device-token').is_file() or state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        parser.exit(1, 'Start the gateway with a private state directory before pairing.\n')
    if args.list_devices:
        devices = list_devices(state)
        if not devices:
            print('No paired devices recorded.')
        else:
            for item in devices:
                print(item)
        return
    if args.revoke_device:
        try:
            removed = revoke_device(state, args.revoke_device)
        except ValueError as error:
            parser.exit(1, f'{error}\n')
        print(f'Revoked {removed} device(s).')
        return
    os.umask(0o077)
    try:
        page = show_qr(state, private_origin(args.address) if args.address else tailscale_origin(), not args.no_open)
    except (OSError, ValueError, ImportError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Pairing window could not open: {error}\n')
    print(f'Pairing window ready ({page}). The QR expires in 10 minutes.')


if __name__ == '__main__':
    main()

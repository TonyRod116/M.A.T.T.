"""Interactive CLI & localhost Web Setup Wizard for M.A.T.T. hardware profiles."""
import argparse
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import webbrowser

from .profiles import (
    PROFILES,
    PROFILE_ORDER,
    detect_hardware,
    recommend_profile,
    write_profile_config,
)
from .server import state_directory


def format_hardware_summary(hw) -> str:
    gpu = f"{hw.gpu_name} ({hw.vram_mb / 1024:.1f} GB VRAM)" if hw.gpu_name else "No NVIDIA GPU detected"
    if hw.is_blackwell:
        gpu += " [Blackwell sm_120 -> CUDA 12.8]"
    elif hw.is_apple_silicon:
        gpu = "Apple Silicon (arm64)"
    return f"{hw.os_name} ({hw.arch}) · {hw.cpu_cores} CPU threads · {hw.ram_gb:.1f} GB RAM · {gpu}"


def render_web_page(hw, recommended: str, csrf_token: str, current_profile: str | None = None) -> str:
    cards = []
    for pid in PROFILE_ORDER:
        spec = PROFILES[pid]
        badge = '<span class="badge">Recommended</span>' if pid == recommended else ""
        active = ' selected' if pid == (current_profile or recommended) else ''
        cards.append(f"""
        <label class="card{active}" data-profile="{escape(pid)}">
          <input type="radio" name="profile" value="{escape(pid)}" {'checked' if pid == (current_profile or recommended) else ''}>
          <div class="card-top"><strong>{escape(spec.name)}</strong>{badge}</div>
          <p class="tagline">{escape(spec.tagline)}</p>
          <div class="meta">
            <span>STT: {escape(spec.stt_backend if spec.stt_backend != 'none' else 'iPhone')} {escape(spec.stt_model)}</span>
            <span>TTS: {escape(spec.tts_backend if spec.tts_backend != 'none' else 'Apple voices')}</span>
            <span>{escape(spec.disk_estimate)} · {escape(spec.vram_estimate)}</span>
          </div>
          <div class="target">{escape(spec.target_hardware)}</div>
        </label>""")
    cards_html = "\n".join(cards)
    hw_line = escape(format_hardware_summary(hw))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>M.A.T.T. Setup Wizard</title>
<style>
  :root {{
    --bg: #111314; --surface: #1f2422; --line: #363d3b;
    --ink: #f2f4f3; --muted: #9aa5a0; --accent: #baded0;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
         background: var(--bg); color: var(--ink); line-height: 1.45; }}
  main {{ max-width: 780px; margin: 0 auto; padding: 32px 20px 64px; }}
  .brand {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-weight: 700; letter-spacing: 0.14em; color: var(--accent); }}
  h1 {{ margin: 8px 0 6px; font-size: 2rem; letter-spacing: -0.03em; }}
  .hw {{ background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 14px 16px; margin: 18px 0 24px; font-size: 0.92rem; color: var(--muted); }}
  .hw strong {{ color: var(--ink); display: block; margin-bottom: 4px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }}
  .card {{ display: block; background: var(--surface); border: 1.5px solid var(--line); border-radius: 14px; padding: 16px; cursor: pointer; transition: border-color .15s ease; }}
  .card.selected {{ border-color: var(--accent); }}
  .card input {{ display: none; }}
  .card-top {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 1.05rem; }}
  .badge {{ background: var(--accent); color: var(--bg); font-size: 0.72rem; font-weight: 700; padding: 2px 8px; border-radius: 999px; }}
  .tagline {{ margin: 8px 0 10px; font-size: 0.9rem; color: var(--ink); }}
  .meta {{ display: flex; flex-direction: column; gap: 3px; font-size: 0.8rem; color: var(--accent); font-family: ui-monospace, monospace; }}
  .target {{ margin-top: 8px; font-size: 0.78rem; color: var(--muted); }}
  .actions {{ margin-top: 24px; display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }}
  button {{ border: 0; border-radius: 10px; padding: 12px 18px; font-size: 0.95rem; font-weight: 600; cursor: pointer; }}
  .primary {{ background: var(--accent); color: var(--bg); }}
  .secondary {{ background: var(--surface); color: var(--ink); border: 1px solid var(--line); }}
  pre {{ margin-top: 20px; background: #0c0e0e; border: 1px solid var(--line); border-radius: 10px; padding: 14px; font-size: 0.82rem; color: var(--muted); overflow-x: auto; white-space: pre-wrap; }}
</style>
</head>
<body>
<main>
  <div class="brand">M.A.T.T.</div>
  <h1>Voice & Hardware Setup</h1>
  <p style="color:var(--muted);margin-top:0">Choose the local voice profile that fits your computer. You can switch profiles anytime.</p>
  <div class="hw"><strong>Detected hardware</strong>{hw_line}</div>
  <div class="grid" id="profiles">{cards_html}</div>
  <div class="actions">
    <button class="primary" id="save">Save profile to config.toml</button>
    <button class="secondary" id="install">Save &amp; run voice installer</button>
    <span id="status" style="color:var(--accent);font-size:0.9rem"></span>
  </div>
  <pre id="output" hidden></pre>
</main>
<script>
const TOKEN = {json.dumps(csrf_token)};
document.querySelectorAll('.card').forEach(card => {{
  card.addEventListener('click', () => {{
    document.querySelectorAll('.card').forEach(c => c.classList.remove('selected'));
    card.classList.add('selected');
    card.querySelector('input').checked = true;
  }});
}});
function chosen() {{
  return document.querySelector('input[name="profile"]:checked').value;
}}
async function apply(runInstall) {{
  const status = document.getElementById('status');
  const out = document.getElementById('output');
  status.textContent = runInstall ? 'Installing selected profile…' : 'Saving config.toml…';
  out.hidden = false;
  out.textContent = '';
  const resp = await fetch('/apply', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json', 'X-Setup-Token': TOKEN}},
    body: JSON.stringify({{profile: chosen(), install: runInstall}})
  }});
  const data = await resp.json();
  status.textContent = resp.ok ? data.message : (data.error || 'Setup failed');
  out.textContent = data.output || data.command || '';
}}
document.getElementById('save').addEventListener('click', () => apply(false));
document.getElementById('install').addEventListener('click', () => apply(true));
</script>
</body>
</html>"""


def create_web_handler(state: Path, repo_root: Path, hw, recommended: str, csrf_token: str,
                       installer_runner=None):
    install_lock = threading.Lock()

    class WizardHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _send(self, code: int, body: bytes, content_type: str):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                html = render_web_page(hw, recommended, csrf_token)
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                return
            if self.path == "/hardware":
                payload = {
                    "hardware": hw.to_dict(),
                    "recommended": recommended,
                    "profiles": [PROFILES[pid].to_dict() for pid in PROFILE_ORDER],
                }
                self._send(200, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")
                return
            self._send(404, b'{"error":"Not found."}', "application/json; charset=utf-8")

        def do_POST(self):
            if self.path != "/apply":
                self._send(404, b'{"error":"Not found."}', "application/json; charset=utf-8")
                return
            supplied = self.headers.get("X-Setup-Token", "")
            if not hmac.compare_digest(supplied, csrf_token):
                self._send(403, b'{"error":"Invalid setup token."}', "application/json; charset=utf-8")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= 4096:
                    raise ValueError
                payload = json.loads(self.rfile.read(length))
                profile_id = payload.get("profile")
                run_install = bool(payload.get("install", False))
                if profile_id not in PROFILES:
                    raise ValueError("Unknown profile.")
            except ValueError:
                self._send(400, b'{"error":"Invalid profile selection."}', "application/json; charset=utf-8")
                return

            config_path = write_profile_config(state, profile_id)
            command = f"bash scripts/install-voice.sh --profile {profile_id} --state {state}"
            if not run_install:
                body = json.dumps({
                    "ok": True,
                    "profile": profile_id,
                    "config": str(config_path),
                    "message": f"Saved '{PROFILES[profile_id].name}' to {config_path}.",
                    "command": f"Next step:\n{command}",
                }).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
                return

            if not install_lock.acquire(blocking=False):
                self._send(429, b'{"error":"An installation is already running."}', "application/json; charset=utf-8")
                return
            try:
                script = repo_root / "scripts/install-voice.sh"
                if installer_runner is not None:
                    code, output = installer_runner(script, profile_id, state)
                else:
                    proc = subprocess.run(
                        ["bash", str(script), "--profile", profile_id, "--state", str(state)],
                        cwd=str(repo_root),
                        capture_output=True,
                        text=True,
                        timeout=1800,
                    )
                    code = proc.returncode
                    output = (proc.stdout + "\n" + proc.stderr).strip()
                if code == 0:
                    msg = f"Profile '{PROFILES[profile_id].name}' installed and saved."
                    self._send(200, json.dumps({"ok": True, "profile": profile_id, "message": msg, "output": output[-4000:]}).encode(), "application/json; charset=utf-8")
                else:
                    self._send(500, json.dumps({"error": f"Installer exited with code {code}.", "output": output[-4000:]}).encode(), "application/json; charset=utf-8")
            finally:
                install_lock.release()

    return WizardHandler


def run_web_wizard(state: Path, repo_root: Path, port: int = 8797, open_browser: bool = True):
    hw = detect_hardware()
    recommended = recommend_profile(hw)
    csrf_token = secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", port), create_web_handler(state, repo_root, hw, recommended, csrf_token))
    url = f"http://127.0.0.1:{port}/"
    print(f"M.A.T.T. Setup Wizard running at {url} (Ctrl+C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def prompt_profile_choice(hw, recommended: str) -> str:
    print("\nM.A.T.T. — Voice & Hardware Setup")
    print("=" * 40)
    print(f"Detected: {format_hardware_summary(hw)}\n")
    for idx, pid in enumerate(PROFILE_ORDER, 1):
        spec = PROFILES[pid]
        tag = "  (Recommended)" if pid == recommended else ""
        print(f"  [{idx}] {spec.name}{tag}")
        print(f"      {spec.tagline}")
        print(f"      STT: {spec.stt_backend} {spec.stt_model} | TTS: {spec.tts_backend} | {spec.disk_estimate} · {spec.vram_estimate}\n")
    default_idx = PROFILE_ORDER.index(recommended) + 1
    while True:
        try:
            raw = input(f"Choose profile [1-4, default {default_idx} ({recommended})]: ").strip().lower()
        except EOFError:
            return recommended
        if not raw:
            return recommended
        if raw in PROFILES:
            return raw
        if raw.isdigit() and 1 <= int(raw) <= len(PROFILE_ORDER):
            return PROFILE_ORDER[int(raw) - 1]
        print("Please enter 1-4 or a profile name (minimal, lite, balanced, studio).")


def main():
    parser = argparse.ArgumentParser(description="Configure M.A.T.T. local voice profile based on your hardware.")
    parser.add_argument("--state", type=Path, default=state_directory(Path.home()))
    parser.add_argument("--profile", choices=("auto", *PROFILE_ORDER), default=None,
                        help="Select hardware profile directly (or 'auto' to pick the detected recommendation).")
    parser.add_argument("--config-only", action="store_true",
                        help="Write config.toml without running scripts/install-voice.sh.")
    parser.add_argument("--json", action="store_true",
                        help="Emit detected hardware and chosen profile as JSON.")
    parser.add_argument("--web", action="store_true",
                        help="Open the local browser Setup Wizard on 127.0.0.1:8797.")
    parser.add_argument("--port", type=int, default=8797)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()

    os.umask(0o077)
    state = args.state.resolve()
    state.mkdir(parents=True, exist_ok=True)
    repo_root = Path(__file__).resolve().parent.parent

    if args.web:
        run_web_wizard(state, repo_root, port=args.port, open_browser=not args.no_open)
        return

    hw = detect_hardware()
    recommended = recommend_profile(hw)
    if args.profile == "auto":
        chosen = recommended
    elif args.profile in PROFILES:
        chosen = args.profile
    elif args.json or not sys.stdin.isatty():
        chosen = recommended
    else:
        chosen = prompt_profile_choice(hw, recommended)

    config_path = write_profile_config(state, chosen)
    if args.json:
        print(json.dumps({
            "hardware": hw.to_dict(),
            "recommended": recommended,
            "profile": chosen,
            "spec": PROFILES[chosen].to_dict(),
            "config": str(config_path),
        }, ensure_ascii=False))
        return

    spec = PROFILES[chosen]
    print(f"\nSaved profile '{spec.name}' ({chosen}) to {config_path}")
    if args.config_only or chosen == "minimal":
        if chosen == "minimal":
            print("Minimal profile needs no extra downloads — your iPhone handles dictation and voices.")
        return
    script = repo_root / "scripts/install-voice.sh"
    subprocess.run(["bash", str(script), "--profile", chosen, "--state", str(state)], check=True)


if __name__ == "__main__":
    main()

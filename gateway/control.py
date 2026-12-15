"""On-demand lifecycle controller for M.A.T.T. (start, stop, status, free VRAM).

Used by the Windows System Tray app, macOS Menu Bar app, and CLI so users can
run M.A.T.T. only when away from their computer and free 100% of GPU VRAM/RAM
whenever they stop or close it.
"""
import argparse
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

from .config import load_config
from .server import state_directory


SERVICE_NAME = "matt-local.service"


def _has_systemd_service() -> bool:
    if not shutil.which("systemctl"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "--user", "cat", SERVICE_NAME],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _pid_file(state: Path) -> Path:
    return state / "gateway.pid"


def _read_pid(state: Path) -> int | None:
    path = _pid_file(state)
    if not path.is_file():
        return None
    try:
        pid = int(path.read_text().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        path.unlink(missing_ok=True)
        return None


def _preferred_python(state: Path) -> str:
    for candidate in (
        state / "voice/venv/bin/python",
        state / "voice/venv/Scripts/python.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _local_request(method: str, port: int, path: str, token: str | None = None, timeout: float = 2.0):
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        conn.request(method, path, body=b"{}" if method == "POST" else None, headers=headers)
        with conn.getresponse() as resp:
            raw = resp.read(65536)
            return resp.status, json.loads(raw) if raw else {}
    except (OSError, ValueError, HTTPException):
        return None, {}
    finally:
        conn.close()


def _device_token(state: Path) -> str | None:
    path = state / "device-token"
    if not path.is_file():
        return None
    try:
        return path.read_text().strip()
    except OSError:
        return None


def get_status(state: Path) -> dict:
    cfg = load_config(state)
    token = _device_token(state)
    code, health = _local_request("GET", cfg.port, "/v1/health", token=token)
    running = code == 200 and bool(health.get("ok"))
    return {
        "running": running,
        "port": cfg.port,
        "profile": cfg.voice_profile,
        "stt": health.get("stt") if running else None,
        "tts": health.get("tts") if running else None,
        "pid": _read_pid(state),
        "systemd": _has_systemd_service(),
    }


def start_gateway(state: Path, repo_root: Path) -> dict:
    status = get_status(state)
    if status["running"]:
        return status
    if _has_systemd_service():
        subprocess.run(["systemctl", "--user", "start", SERVICE_NAME], check=True, timeout=15)
    else:
        python_bin = _preferred_python(state)
        state.mkdir(parents=True, exist_ok=True)
        log_file = (state / "gateway.log").open("ab")
        proc = subprocess.Popen(
            [python_bin, "-B", "-m", "gateway.server", "--state", str(state)],
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            start_new_session=True,
        )
        log_file.close()
        _pid_file(state).write_text(str(proc.pid))
    for _ in range(25):
        current = get_status(state)
        if current["running"]:
            return current
        time.sleep(0.2)
    return get_status(state)


def stop_gateway(state: Path) -> dict:
    if _has_systemd_service():
        subprocess.run(["systemctl", "--user", "stop", SERVICE_NAME], check=False, timeout=15)
    pid = _read_pid(state)
    if pid is not None:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(25):
            if _read_pid(state) is None:
                break
            time.sleep(0.2)
        if _read_pid(state) is not None:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        _pid_file(state).unlink(missing_ok=True)
    return get_status(state)


def unload_vram(state: Path) -> dict:
    cfg = load_config(state)
    token = _device_token(state)
    code, payload = _local_request("POST", cfg.port, "/v1/voice/unload", token=token, timeout=5.0)
    if code == 200:
        return payload
    return {"ok": False, "unloaded": []}


def main():
    parser = argparse.ArgumentParser(description="Start, stop, or inspect M.A.T.T. on demand.")
    parser.add_argument("action", choices=("status", "start", "stop", "restart", "unload-vram"))
    parser.add_argument("--state", type=Path, default=state_directory(Path.home()))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    state = args.state.resolve()
    repo_root = Path(__file__).resolve().parent.parent

    if args.action == "status":
        result = get_status(state)
    elif args.action == "start":
        result = start_gateway(state, repo_root)
    elif args.action == "stop":
        result = stop_gateway(state)
    elif args.action == "restart":
        stop_gateway(state)
        result = start_gateway(state, repo_root)
    else:
        result = unload_vram(state)

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    elif args.action == "unload-vram":
        print("VRAM released." if result.get("ok") else "M.A.T.T. is not running.")
    else:
        state_label = "Running" if result.get("running") else "Stopped (0 GB VRAM)"
        print(f"M.A.T.T. · {state_label} (profile: {result.get('profile', 'auto')})")


if __name__ == "__main__":
    main()

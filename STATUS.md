# Project status

M.A.T.T. (*Much Above Typical Tech*) combines a lightweight localhost Desktop Visor HUD, a native SwiftUI iPhone companion, and a private Python gateway. The interface supports English and Spanish dictation with adaptive silence detection and single-voice playback control.

## Verified locally

- **Native Desktop App (, ):** Self-contained Tauri v2 + Rust Windows 11 app (4.1 MB binary, ~32 MB RAM) with frameless Acrylic cockpit, center-screen floating HUD overlay on active cursor monitor without stealing focus (global ), native WASAPI mic + adaptive VAD, single-channel  playback, system tray VRAM controls, native notifications, and automatic WSL gateway startup. Verified via Playwright (zero console errors) and live Windows 11 run.
- **Desktop Visor HUD (`gateway/desktop/`, `scripts/matt-desktop.ps1`):** Serene dark HUD served strictly over loopback (`127.0.0.1:8794/desktop`) with zero external dependencies, strict CSP (`style-src 'self'`), reactive optical voice core (`Alt+Space`), adaptive end-of-speech auto-send, single-voice `AbortController` mutex, `Ctrl+K` palette, and slide-over System / Git Diff / Local Studio / Parallel Thread drawer. Verified via Playwright on fictional data at `1440×900` and `960×1040` with zero console errors.
- **Multi-provider gateway (`gateway/`):**
  - **Codex CLI:** Starts and resumes native sessions in a read-only workspace with live step progress (`jobs.progress`) over SSE and per-turn token receipts.
  - **Claude Code CLI:** Starts and resumes native sessions with tools disabled, native turn previews, and subscription verification.
  - **Antigravity (`agy acp`):** Real JSON-RPC stdio client with native session resume, paid API key stripping, included-quota verification, and permanent read-only `--sandbox` enforcement for Trading.
  - **Local AI & VRAM Arbiter (`vram.py`, `local_bridge.py`, `local_fast.py`):** Coordinates GPU headroom (`sierra_safe` default, `balanced_gpu`, `studio_max`), supports optional Tier-1 CPU instant replies (`0 MiB VRAM`), optional localhost Local Studio bridge, and direct reuse of existing local STT/TTS weights via `config.toml`.
- **Native iPhone client (`ios/Jarvis/`):** SwiftUI app with `AVAudioEngine` 5-band real-time voice waves, hardware AEC barge-in, continuous voice mode, spoken version/thread matching, layered diagnostics (`GET /v1/diagnostics`), and single-screen quota telemetry.
- **Automated tests:** `python3 -B -m unittest discover -s tests -v` passes all 74 tests locally. Use the manual GitHub Actions simulator workflow (`workflow_dispatch`) for native iPhone simulator captures on fictional data. [Tests](tests/) · [Setup](docs/SETUP.md) · [TestFlight](docs/TESTFLIGHT.md)

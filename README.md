# M.A.T.T.

**Much Above Typical Tech**

*A serene, voice-first command visor for desktop and iPhone—built to steer all of your local coding agents, repositories, and local GPU models from one place.*

M.A.T.T. puts a real-time optical HUD and voice cockpit in front of the AI coding tools already running on your machine. Speak naturally in English or Spanish to jump across workspaces (**M.A.T.T.**, **BuildApp**, **Trading**, **RaS**, **Local**), continue real **Codex**, **Claude Code**, **Antigravity (ACP)**, or **Local Studio** sessions by their native IDs, inspect live git diffs, and keep your GPU headroom protected—without copy-pasting prompts or locking yourself into disposable cloud chats.

<p align="center">
  <a href="docs/screenshots/desktop-visor.png"><img src="docs/screenshots/desktop-visor.png" width="66%" alt="M.A.T.T. Native Desktop Cockpit with reactive optical voice core, workspaces, and quiet telemetry" /></a>
  <a href="docs/screenshots/desktop-hud-overlay.png"><img src="docs/screenshots/desktop-hud-overlay.png" width="24%" alt="M.A.T.T. center-screen floating HUD overlay with live voice waves" /></a>
</p>

<p align="center">
  <strong>M.A.T.T. Native Desktop App (Tauri v2 + Rust · 4.1 MB · ~32 MB RAM)</strong> — frameless Windows 11 Acrylic cockpit + center-screen floating HUD overlay (global <code>Alt+Space</code> without stealing focus), native WASAPI voice + adaptive VAD, hardware single-voice <code>rodio</code> playback, Windows system tray, and slide-over System / Diff / Local Studio / Parallel Thread drawer.<br/>
  <sub>Captured with fictional conversations and sample telemetry figures.</sub>
</p>

<p align="center">
  <a href="docs/screenshots/listening.png"><img src="docs/screenshots/listening.png" width="22%" alt="M.A.T.T. iPhone listening with the machined acoustic voice dial" /></a>
  <a href="docs/screenshots/conversations.png"><img src="docs/screenshots/conversations.png" width="22%" alt="Live multi-AI conversation inbox with Running status" /></a>
  <a href="docs/screenshots/roberto.png"><img src="docs/screenshots/roberto.png" width="22%" alt="Conversation thread with completed reply, audio playback, and token receipt" /></a>
  <a href="docs/screenshots/quotas.png"><img src="docs/screenshots/quotas.png" width="22%" alt="Single-screen usage dashboard for Codex, Claude, and Antigravity" /></a>
</p>

<p align="center">
  <strong>iPhone Companion</strong> · <strong>Talk</strong> · <strong>Pick a thread</strong> · <strong>Follow live</strong> · <strong>Watch your limits</strong><br/>
  <sub>Native SwiftUI iPhone simulator captures with fictional conversations and sample usage figures. Tap any screen to enlarge.</sub>
</p>

---

## What talking to M.A.T.T. actually feels like

> **You:** *“Open BuildApp.”*  
> **M.A.T.T.:** *“Hi Tony, M.A.T.T. here. Apple login is running. Which BuildApp conversation should we pick up?”*  
> **You:** *“1.5.1 and check which tests are still missing.”*  
> **M.A.T.T.:** *“Sending to v1.5.1 release, Codex.”* *(task dispatched — stops listening automatically on pause)*  
> **M.A.T.T. *(a minute later)*:** *“By the way, your Trading audit finished.”*  
> **You *(mid-sentence)*:** *“Wait, tell me what it found.”* *(M.A.T.T. stops speaking immediately and listens)*

Only want to browse? Say *“Open the BuildApp repo”* — M.A.T.T. opens the workspace with **zero prompts sent** and **zero tokens spent**.

---

## Why build this instead of another chat app?

Most AI frontends trap you in isolated cloud chats that have no awareness of your local repositories, git working tree, or running CLI sessions. M.A.T.T. sits directly over your real local stack:

- **Same real threads, zero copy-paste.** Resume existing **Codex CLI**, **Claude Code**, **Antigravity (`agy acp`)**, and **Local Studio** sessions by their native IDs across desktop and iPhone.
- **Calm HUD, not dashboard soup.** The Desktop Visor (`http://127.0.0.1:8794/desktop` + `scripts/matt-desktop.ps1`) opens directly to a focused optical voice core with adaptive end-of-speech auto-send (`Alt+Space`), a single-voice playback mutex (zero overlapping voices), and a collapsible slide-over drawer for **System / Quotas / VRAM**, **Git Diff**, **Local Studio**, and a **Parallel Second Thread**.
- **Tier-1 instant local brain (`0 MiB VRAM`).** An optional lightweight CPU model (`Qwen3-0.6B` via `llama-server`) provides ~200–350 ms spoken backchannels and zero-quota quick answers without touching your GPU.
- **Your GPU stays protected.** The built-in **VRAM Arbiter** (`sierra_safe` default, plus `balanced_gpu` and `studio_max`) reads live `nvidia-smi` headroom, keeps 4 GB free for demanding desktop/multi-monitor apps, unloads voice engines before heavy local studio jobs, and drops to `0 MiB` on demand.

---

## Architecture

```mermaid
flowchart LR
    Desktop["M.A.T.T. Desktop Visor<br/>Loopback HUD · Reactive Optical Core<br/>Auto-Send VAD · Git Diff · Ctrl+K"]
    iPhone["iPhone App (SwiftUI · iOS 17+)<br/>AVAudioEngine 5-Band Waves · AEC Barge-In<br/>Continuous Voice · Live Steps · Diagnostics"]
    TS["Private HTTPS<br/>(Tailscale Serve)"]
    GW["Python Gateway (WSL / Linux / macOS)<br/>HTTP + SSE /v1/events · /v1/system · /v1/diagnostics<br/>SQLite WAL · VRAM Arbiter · Multi-AI Catalog"]
    Voice["Adaptive Local Voice & Tier-1 CPU<br/>faster-whisper (CUDA/CPU) · Kokoro / Qwen3-TTS / Piper<br/>Tier-1 CPU LLM (0 MiB VRAM)"]
    Agents["Local & Subscription Agents<br/>Codex CLI · Claude CLI · Antigravity ACP<br/>Optional Local Studio & Hermes Bridge"]
    Push["Apple Push (APNs)<br/>Zero-leak lock-screen alerts"]

    Desktop <--> GW
    iPhone <--> TS <--> GW
    GW <--> Voice
    GW <--> Agents
    GW --> Push --> iPhone
```

### Highlights
- **Desktop Visor HUD (`gateway/desktop/`):** Zero external JS/CSS dependencies, strict `Content-Security-Policy` (`style-src 'self'`), loopback-only token injection, adaptive silence detection (`1.15 s` after normal phrases, `1.55 s` after short commands), single-voice `AbortController` playback mutex, live SSE updates, syntax-colored Git Diff, and clean half-screen responsiveness.
- **Instant `<15 ms` iPhone voice waves & hardware AEC barge-in:** `AVAudioEngine` 512-sample taps drive 5 live Goertzel frequency bands inside `Canvas` at 60/120 fps with zero SwiftUI re-renders; `.voiceChat` echo cancellation lets you interrupt M.A.T.T. mid-sentence just by talking.
- **Spoken version & thread matching:** Say *“1.5.1”*, *“one point five point one”*, or *“1.5.1 and tell me what failed”* to open or dispatch in one breath.
- **Live step radar & layered diagnostics:** Execution steps (`jobs.progress`) persist in SQLite and stream over SSE even across signal drops; `GET /v1/diagnostics` pinpoints Tailscale, gateway, voice, or provider/quota issues in one tap.
- **Strict safety defaults:** Loopback-only Desktop UI, Tailscale-only remote HTTPS, 10-minute single-use QR pairing with per-device revocation, read-only Codex sandboxes, tool-free Claude runs with verified subscription quotas, sanitized Antigravity ACP env (strips paid API keys + permanent read-only `--sandbox` on Trading), and lock-screen-safe APNs alerts.

---

## Provider support

| Provider | What works today |
| --- | --- |
| **Codex CLI** | Start or resume existing sessions in a read-only workspace, with live step progress and token receipts. |
| **Claude Code CLI** | Start or resume existing sessions with tools disabled, native turn previews, and verified subscription checks. |
| **Antigravity (`agy acp`)** | Real ACP JSON-RPC execution and exact native session resume on your included subscription (paid API keys stripped, quota verified, permanent read-only `--sandbox` for Trading). |
| **Local Studio & Tier-1 CPU** | Optional localhost bridge to local GPU specialists/orchestrators plus a `0 MiB VRAM` CPU fast responder for instant replies and zero-quota questions. |

---

## Adaptive local voice & VRAM profiles

Run `python3 -B -m gateway.setup_wizard --web` (or `bash scripts/install-voice.sh --profile auto`) to detect your GPU/VRAM/RAM—including Blackwell RTX 50-series `cu128`, 4–8 GB GPUs, Apple Silicon, or CPU-only machines—or point `[voice.stt] model_path` / `[voice.tts] qwen3_model_path` in `config.toml` directly to existing local weights with zero gigabytes duplicated:

| Profile | Target hardware | Speech-to-Text (STT) | Text-to-Speech (TTS) | Idle VRAM |
| --- | --- | --- | --- | --- |
| **Studio** | 12+ GB NVIDIA GPU (e.g. RTX 5070 Ti) | `faster-whisper large-v3-turbo` FP16 / `int8_float16` | **Qwen3-TTS 1.7B** (expressive EN / ES voices) | `0 MiB` |
| **Balanced** | 4–8 GB GPU / Apple Silicon | `faster-whisper small` / `large-v3-turbo` `int8_float16` | **Kokoro-82M** ONNX + LRU phrase cache (`<1 ms`) | `0 MiB` |
| **Lite** | CPU-only | `faster-whisper small` INT8 | **Piper** (EN / ES) | `0 MiB` |
| **Minimal** | Zero PC footprint | iPhone on-device dictation | Apple Enhanced / Premium voices | `0 MiB` |

> **On-demand launcher, tray & menu bar:** Open M.A.T.T. Desktop in a dedicated app window on Windows with `scripts/matt-desktop.ps1`, switch VRAM policy (`Sierra-safe` / `Balanced` / `Studio Max`) or release VRAM to `0 MiB` in one click, or manage the gateway from the Windows tray (`scripts/install-tray-shortcut.ps1`) or macOS menu bar (`scripts/install-mac-menubar.sh`).

---

## Quick start

### Run the local test suite

```sh
python3 -B -m unittest discover -s tests -v
```

### Launch M.A.T.T. Desktop locally

```sh
python3 -B -m gateway.server
```

Then open `http://127.0.0.1:8794/desktop` (or run `scripts/matt-desktop.ps1` on Windows).

### Take the iPhone UI showcase for a spin (no Mac needed)

```sh
bash scripts/stage-local-preview.sh
python3 -B -m http.server 8796 --bind 127.0.0.1 --directory build/preview/local-showcase
```

Then open `http://127.0.0.1:8796`.

---

## Repository map

| Piece | Path |
| --- | --- |
| Native Desktop App (Tauri v2 + Rust, center floating HUD, WASAPI/rodio, tray) | [desktop](desktop/) |
| Localhost Desktop Web UI fallback | [gateway/desktop](gateway/desktop/) |
| Python gateway (HTTP/SSE, Antigravity ACP, VRAM arbiter, Tier-1 CPU, Local bridge, STT/TTS, quotas) | [gateway](gateway/) |
| Native SwiftUI iPhone app (`AVAudioEngine` waves, barge-in, diagnostics & views) | [ios/Jarvis](ios/Jarvis/) |
| Optional machine configuration template | [config.example.toml](config.example.toml) |
| Desktop launcher, voice installer, Windows tray, macOS menu bar & pairing scripts | [scripts](scripts/) |
| Setup & design guides | [SETUP](docs/SETUP.md) · [DESIGN](DESIGN.md) · [TESTFLIGHT](docs/TESTFLIGHT.md) |
| Automated test suite (74 tests) | [tests](tests/) |

<sub>*Naming note:* Branded **M.A.T.T.** (*Much Above Typical Tech*); the Xcode folder remains `ios/Jarvis/` solely for bundle and TestFlight continuity.</sub>

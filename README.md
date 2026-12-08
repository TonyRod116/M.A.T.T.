# M.A.T.T.

**Much Above Typical Tech**

M.A.T.T. is a native iPhone app and private Python gateway for working with coding agents on your computer by voice. Say *“Hola Dalio, entra al repo AMT MM2 y sigue el trabajo existente”* and M.A.T.T. opens that exact conversation and sends only the task—or say *“Quiero entrar al repo AMT MM2”* to simply open it with zero prompts sent. If two threads match, it asks which one.

## The app in action

**Talk** · **Find a thread** · **Read a reply** · **Check usage**

<p align="center">
  <a href="docs/screenshots/voice.png"><img src="docs/screenshots/voice.png" width="22%" alt="M.A.T.T. listening, with the audio ring around the microphone" /></a>
  <a href="docs/screenshots/conversations.png"><img src="docs/screenshots/conversations.png" width="22%" alt="Conversation list with project and provider filters" /></a>
  <a href="docs/screenshots/thread.png"><img src="docs/screenshots/thread.png" width="22%" alt="A Trading thread with a completed reply and its model and effort" /></a>
  <a href="docs/screenshots/usage.png"><img src="docs/screenshots/usage.png" width="22%" alt="Five-hour and weekly usage for Codex, Claude, and Gemini" /></a>
</p>

*(Native iPhone simulator captures using fictional conversations and sample usage figures. Select any screen to enlarge it.)*

## Architecture

```mermaid
flowchart LR
    iPhone["iPhone App (SwiftUI · iOS 17+)<br/>Reactive Voice Dial · AEC Barge-In<br/>Live Steps · Diagnostics · Usage"]
    TS["Private HTTPS<br/>(Tailscale Serve)"]
    GW["Python Gateway (WSL / Linux / macOS)<br/>HTTP API · SSE /v1/events · /v1/diagnostics<br/>SQLite WAL · Multi-AI Catalog Sync"]
    Voice["Local Voice Engines (Auto Pre-Warm)<br/>faster-whisper (CUDA/CPU) · Qwen3-TTS / Kokoro / Piper"]
    Agents["Local Coding Clients<br/>Codex CLI (read-only) · Claude CLI (tool-free)"]
    Push["Apple Push (APNs)<br/>Generic lock-screen alerts"]

    iPhone <--> TS <--> GW
    GW <--> Voice
    GW <--> Agents
    GW --> Push --> iPhone
```

## What it does

- **Voice-first native iPhone app (SwiftUI, iOS 17+):**
  - **Reactive acoustic voice dial:** Machined 60-tick dial with real-time 40 Hz adaptive auto-gain and rolling voice-wave ribbons responding live to every syllable (with full Reduce Motion and VoiceOver support), plus a text composer and Markdown code-block rendering with one-tap copy.
  - **Hands-free barge-in & adaptive turn endpointing *(TestFlight pilot)*:** While M.A.T.T. reads a reply aloud, hardware acoustic echo cancellation (`.voiceChat`) detects sustained speech (`≥320 ms` over ambient noise) so speaking immediately silences playback and opens listening. Adaptive silence detection finishes faster (`1.05 s`) after full phrases while staying patient (`1.8 s`) after brief openings.
  - **Auto-reconnect:** Reconnects automatically on launch and foreground resume, with quick retries over Tailscale and screen-awake protection while transcribing on your PC.
- **Adaptive local voice profiles (`Minimal` · `Lite` · `Balanced` · `Studio`) *(TestFlight pilot)*:**
  - Automatically adapts to your computer’s GPU/VRAM/RAM—from `Minimal` (iPhone on-device dictation + Apple voices, 0 MB PC overhead) and `Lite` (CPU `faster-whisper small` + `Piper`), up to `Balanced` (4–8 GB GPU `faster-whisper` + `Kokoro-82M` ONNX) and `Studio` (12+ GB GPU `faster-whisper large-v3-turbo` FP16 + `Qwen3-TTS 1.7B`).
  - **Zero idle VRAM with background pre-warming:** Models stay unloaded (`0 MiB` VRAM) when idle and warm up in the background as soon as you open the app, keeping local GPU transcription around `~1–2 s` and first reply synthesis under `1 s`, plus on-demand Windows System Tray / macOS Menu Bar shutdown controls.
- **Conversation continuity, live progress & recovery:**
  - Discovers local Codex, Claude Code, and Antigravity sessions, keeps original thread IDs and provider boundaries intact, and streams live step progress (*“Reading repository files…”*, *“Running: …”*, *“Writing reply…”*) over SSE (`/v1/events`) backed by SQLite so reconnecting after a signal drop restores the exact current or last step.
- **Pure repository navigation vs. prompt routing (zero tokens):**
  - Distinguish entering a workspace (*“Quiero entrar al repo AMT MM2”* / *“Hello Dalio”* → browse/open with **0 prompts sent**) from entering + dispatching (*“Hola Dalio, entra al repo AMT MM2 y sigue el trabajo existente”* → opens the thread and sends only the task).
  - Status checks (*“What is running?”*), quota questions, explicit new threads with model/effort defaults (*“Hola Dalio, quiero empezar una nueva conversación con Claude Opus 5.5 High”*), `/rename`, `/model`, `/effort`, job cancellation, and completion alerts run locally with zero model tokens.
- **Layered connection diagnostics *(TestFlight pilot)*:**
  - One-tap diagnostic view checking **Tailscale HTTPS link** (RTT in ms or exact DNS/VPN/host cause), **gateway health** (uptime, active jobs, SSE clients), **PC voice warm/cold status**, and **provider CLI & quota freshness** (highlighting stale readings >15 minutes old).
- **Security by default:** Private Tailscale-only HTTPS, single-use 10-minute QR pairing with Keychain storage and device revocation, read-only Codex sandboxes, tool-free Claude runs with verified included allowance, and lock-screen-safe APNs alerts with no private text.

| Provider | Support |
| --- | --- |
| **Codex** | Start or resume supported sessions in a read-only workspace, with live step progress. |
| **Claude Code CLI** | Start or resume supported sessions with tools disabled, native turn previews, and verified subscription access. |
| **Gemini / Antigravity** | Discover existing conversations and usage readings. Sending requests is still in development. |

## Choose a more natural voice

- **On your PC *(TestFlight pilot)*:** Install local **Qwen3-TTS**, **Kokoro-82M**, or **Piper** and enable **Settings → Voice → Reply voice → Local voice on PC**.
- **On your iPhone (zero PC overhead / automatic fallback):**
  1. Go to **iPhone Settings → Accessibility → Read & Speak (Spoken Content) → Voices** and download an **Enhanced** or **Premium** voice in your language ([Apple’s voice guide](https://support.apple.com/en-us/111798)).
  2. In **M.A.T.T. → Settings → Voice**, pick and preview your preferred voice per assistant (M.A.T.T. prioritizes installed Premium/Enhanced voices automatically when set to Default).

## Try it or review the source

- **Public preview snapshot:** Open [`ios/Jarvis.xcodeproj`](ios/Jarvis.xcodeproj/project.pbxproj) in Xcode on a Mac with an iPhone simulator, or run `bash scripts/capture-ios.sh` to capture sample flows using fictional data and no AI credentials.
- **Internal TestFlight pilot:** Features marked *(TestFlight pilot)* are live in the private release branch and internal TestFlight build, ahead of this public code snapshot. See [Local setup](docs/SETUP.md) and [TestFlight release notes](docs/TESTFLIGHT.md).
- **Validation:** Run the gateway test suite locally with:

```sh
python3 -B -m unittest discover -s tests -v
```

## Where things live

| Component | Path |
| --- | --- |
| Native SwiftUI iPhone app | [ios/Jarvis](ios/Jarvis/) |
| Python gateway (HTTP/SSE, SQLite store, routing, voice & provider adapters) | [gateway](gateway/) |
| Helper, capture & release scripts | [scripts](scripts/) |
| Simulator & release workflows | [Workflows](.github/workflows/) · [Codemagic](codemagic.yaml) |
| Documentation & project records | [SETUP](docs/SETUP.md) · [DESIGN](DESIGN.md) · [TESTFLIGHT](docs/TESTFLIGHT.md) · [Memory](.memory/README.md) · [Beads](.beads/README.md) |

> **Naming note:** The app is branded **M.A.T.T.** (*Much Above Typical Tech*); the Xcode project folder remains `ios/Jarvis/` for bundle and TestFlight continuity.

One microphone. Several opinions. No committee meeting required.

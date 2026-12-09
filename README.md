# M.A.T.T.

**Much Above Typical Tech**

*Because typing terminal prompts on a 5.4-inch iPhone screen while walking the dog is a crime against productivity.*

M.A.T.T. puts a real-time voice cockpit in front of the coding agents already running on your computer. Talk to it like Tony Stark talking to J.A.R.V.I.S.—switch repos, check who finished what, interrupt it mid-sentence when you change your mind, and keep multiple threads moving in parallel without opening a laptop (in English or Spanish).

<p align="center">
  <a href="docs/screenshots/voice.png"><img src="docs/screenshots/voice.png" width="22%" alt="M.A.T.T. listening with the machined acoustic voice dial" /></a>
  <a href="docs/screenshots/conversations.png"><img src="docs/screenshots/conversations.png" width="22%" alt="Live multi-AI conversation inbox with Running status" /></a>
  <a href="docs/screenshots/thread.png"><img src="docs/screenshots/thread.png" width="22%" alt="Conversation thread with completed reply, audio playback, and token receipt" /></a>
  <a href="docs/screenshots/usage.png"><img src="docs/screenshots/usage.png" width="22%" alt="Single-screen usage dashboard for Codex, Claude, and Gemini" /></a>
</p>

<p align="center">
  <strong>Talk</strong> · <strong>Pick a thread</strong> · <strong>Follow live</strong> · <strong>Watch your limits</strong><br/>
  <sub>Native iPhone simulator captures (Graphite Studio UI) with fictional conversations and sample usage figures. Tap any screen to enlarge.</sub>
</p>

---

## What talking to M.A.T.T. actually feels like

> **You:** *“Hey Roberto.”*  
> **Roberto:** *“Hi Tony, Roberto here. Apple login is running. Which BuildApp conversation should we pick up?”*  
> **You:** *“1.5.1 and check which tests are still missing.”*  
> **Roberto:** *“Sending to v1.5.1 release, Codex.”* *(subtle chime — task dispatched)*  
> **M.A.T.T. *(a minute later)*:** *“By the way Tony, Dalio finished in AMT MM2.”*  
> **You *(mid-sentence)*:** *“Wait, tell me what he found.”* *(M.A.T.T. stops speaking immediately and listens)*

Only want to look around? Say *“Open the AMT MM2 repo”* — M.A.T.T. opens the workspace with **zero prompts sent** and **zero tokens spent**.

---

## Why build this instead of using a chat app?

Most mobile AI apps trap you in disposable cloud chats that have no idea what is happening in your local repositories. Meanwhile, your real work lives on your PC inside Codex CLI and Claude Code sessions.

M.A.T.T. bridges that gap cleanly:
- **Same real threads, zero copy-paste.** Resume your existing Codex and Claude sessions by their original IDs so switching between iPhone and desktop is seamless.
- **Hands-free, not tap-heavy *(TestFlight pilot)*.** Continuous J.A.R.V.I.S. conversation mode talks back with personality, summarizes code-heavy replies into 1–2 spoken sentences, re-opens the mic naturally, and stays quiet the instant you tap the header mute button or say *“thanks”* / *“that's all”*.
- **Your GPU stays free for work or gaming *(TestFlight pilot)*.** Voice models sleep at **0 MiB VRAM** until you open the app, warm up automatically in the background, and shut down completely from your Windows taskbar tray or macOS menu bar when you're back at your desk.

---

## Under the hood (the nerdy bits)

```mermaid
flowchart LR
    iPhone["iPhone App (SwiftUI · iOS 17+)<br/>AVAudioEngine 5-Band Waves · AEC Barge-In<br/>Continuous Voice · Live Steps · Diagnostics"]
    TS["Private HTTPS<br/>(Tailscale Serve)"]
    GW["Python Gateway (WSL / Linux / macOS)<br/>HTTP + SSE /v1/events · /v1/diagnostics<br/>SQLite WAL · Multi-AI Catalog Sync"]
    Voice["Adaptive Local Voice (0 MiB Idle)<br/>faster-whisper (CUDA/CPU) · Qwen3 / Kokoro / Piper"]
    Agents["Local Coding Clients<br/>Codex CLI (read-only) · Claude CLI (tool-free)"]
    Push["Apple Push (APNs)<br/>Zero-leak lock-screen alerts"]

    iPhone <--> TS <--> GW
    GW <--> Voice
    GW <--> Agents
    GW --> Push --> iPhone
```

### The features that make it feel alive *(internal TestFlight pilot)*
- **Instant `<15 ms` voice waves (zero inertia):** PC dictation captures directly from `AVAudioEngine` (512-sample taps, 5 live Goertzel frequency bands from `180 Hz` to `4200 Hz`) into a lock-guarded `LiveAudioMeter` read at 60/120 fps inside `Canvas` with **0 SwiftUI view re-renders**. The moment you speak, the arcs erupt; the moment you pause, they snap flat in ~80 ms.
- **Interruptible voice (hardware AEC barge-in):** While M.A.T.T. reads a reply aloud, iOS `.voiceChat` hardware echo cancellation filters out its own speaker so you can interrupt naturally just by speaking (`≥320 ms` above ambient noise)—plus adaptive silence detection (`1.05 s` after full phrases, `1.8 s` after brief openings).
- **Spoken version & thread matching:** Say *“1.5.1”*, *“one point five point one”*, or *“1.5.1 and tell me what failed”*—normalizes spoken numbers and dotted versions (`1.5.1` ↔ `v1.5.1`), narrows if two threads collide, or picks and dispatches in one breath.
- **Live step radar (even across signal drops):** Execution steps (`jobs.progress`) persist in SQLite and stream over SSE (*“Reading repository files…”*, *“Running: …”*, *“Writing reply…”*). Lose coverage in an elevator, reconnect two minutes later, and you still see the exact current or last step.
- **One-tap layered diagnostics:** Tap `Connected` / `Offline` → **Run diagnostics** to pinpoint which layer broke: **Tailscale HTTPS** (live RTT in ms or exact VPN/DNS/TLS error), **gateway health** (uptime, active jobs, SSE), **PC voice** (STT/TTS warm vs. cold + *Warm up now* button), and **AI providers** (CLI readiness + stale-quota warnings if >15 min old).
- **Zero-token local commands:** Check what's running (*“What is running?”*), check quotas, browse repos, open blank threads with explicit defaults (*“Hey Dalio, start a new conversation with Claude Opus 5.5 High”*), `/rename`, `/model`, `/effort`, cancel jobs, and watch completions—all locally for 0 tokens.
- **Paranoid security defaults:** Tailscale-only HTTPS, 10-minute single-use QR pairing with per-device revocation, iPhone Keychain storage, read-only Codex sandboxes, tool-free Claude runs with verified included allowance, and lock-screen-safe APNs alerts with zero private text.

---

## Adaptive local voice profiles *(TestFlight pilot)*

| Profile | Target hardware | Speech-to-Text (STT) | Text-to-Speech (TTS) | Idle VRAM |
| --- | --- | --- | --- | --- |
| **Studio** | 12+ GB NVIDIA GPU | `faster-whisper large-v3-turbo` FP16 | **Qwen3-TTS 1.7B** (expressive EN / ES voices) | `0 MiB` |
| **Balanced** | 4–8 GB GPU / Apple Silicon | `faster-whisper small` / `large-v3-turbo` `int8_float16` | **Kokoro-82M** ONNX + LRU phrase cache (`<1 ms`) | `0 MiB` |
| **Lite** | CPU-only | `faster-whisper small` INT8 | **Piper** (EN / ES) | `0 MiB` |
| **Minimal** | Zero PC footprint | iPhone on-device dictation | Apple Enhanced / Premium voices | `0 MiB` |

---

## Provider support

| Provider | What works today |
| --- | --- |
| **Codex** | Start or resume existing sessions in a read-only workspace, with live step progress. |
| **Claude Code CLI** | Start or resume existing sessions with tools disabled, native turn previews, and verified subscription access. |
| **Gemini / Antigravity** | Discover existing conversations and usage readings. Dispatching turns is still in development. |

---

## Try it or review the source

- **Public preview snapshot:** Open [`ios/Jarvis.xcodeproj`](ios/Jarvis.xcodeproj/project.pbxproj) in Xcode on a Mac with an iPhone simulator, or run `bash scripts/capture-ios.sh` to capture the sample flows using fictional data and no AI credentials.
- **Internal TestFlight pilot:** Features marked *(TestFlight pilot)* are already live in the private release branch and internal TestFlight build, ahead of this public code snapshot. See [Local setup](docs/SETUP.md) and [TestFlight release notes](docs/TESTFLIGHT.md).
- **Run the gateway test suite locally:**

```sh
python3 -B -m unittest discover -s tests -v
```

---

## Where everything lives

| Piece | Path |
| --- | --- |
| Native SwiftUI app | [ios/Jarvis](ios/Jarvis/) |
| Python gateway (HTTP/SSE, SQLite store, routing, voice & provider adapters) | [gateway](gateway/) |
| Helper, capture & release scripts | [scripts](scripts/) |
| Simulator & release pipelines | [Workflows](.github/workflows/) · [Codemagic](codemagic.yaml) |
| Documentation & project records | [SETUP](docs/SETUP.md) · [DESIGN](DESIGN.md) · [TESTFLIGHT](docs/TESTFLIGHT.md) · [Memory](.memory/README.md) · [Beads](.beads/README.md) |

<sub>*Naming note:* Branded **M.A.T.T.** (*Much Above Typical Tech*); the Xcode folder remains `ios/Jarvis/` for bundle and TestFlight continuity.</sub>

---

**One microphone. Multiple coding agents. Zero laptop required.**

# Local setup

The SwiftUI app uses iOS 17 or later. To preview the interface in an iPhone simulator, use Xcode or run `bash scripts/capture-ios.sh` on a Mac. The preview scenes use fictional data.

For the interactive browser preview, run the staging script and open localhost port 8796:

```sh
bash scripts/stage-local-preview.sh
python3 -B -m http.server 8796 --bind 127.0.0.1 --directory build/preview/local-showcase
```

The browser preview uses sample conversations, requests and usage values. If you grant microphone access, the voice meter measures volume in the browser. The dictation flow still uses sample text.

## Private gateway

The gateway listens on the paired computer at `127.0.0.1:8794`. Copy [config.example.toml](../config.example.toml) to `~/.local/state/matt/config.toml` (`chmod 600`) to customize workspaces, binaries, APNs topic, or voice backends without editing code. Workspaces that do not exist locally are skipped gracefully; only the `jarvis` workspace is always active.

By default, the gateway looks for the authenticated Codex CLI at `~/.local/bin/codex`, the local routing script at `~/litellm/ai_route.py`, and the local usage monitor at `127.0.0.1:8787/snapshot`. This checkout does not contain companion projects or provider sessions.

Private state lives under `~/.local/state/matt` (SQLite runs in WAL mode). The included [systemd user service](../ops/matt-local.service) picks up the voice virtualenv automatically on `PATH` and reads optional environment variables (such as `MATT_APNS_CONFIG`) from `~/.local/state/matt/env`. To start manually, retrieve the pairing code in a private terminal and then start the service.

```sh
python3 -B -m gateway.server --show-token
python3 -B -m gateway.server
```

To audit or revoke paired iPhones at any time:

```sh
python3 -B -m gateway.pairing --list-devices
python3 -B -m gateway.pairing --revoke-device <prefix|all>
```

### Run on demand & free GPU VRAM (Windows Tray `^` / macOS Menu Bar)

Voice models load lazily (0 VRAM until first use) and unload automatically after 5 minutes of inactivity. If you only want M.A.T.T. running when you head out — and shut down completely to **0 MB VRAM/RAM** when you're gaming or working locally — use the native tray / menu bar controller (zero third-party dependencies):

- **Windows (appears in the `^` taskbar system tray):**
  ```powershell
  # From PowerShell (WSL mode):
  .\scripts\install-tray-shortcut.ps1 -Distro Ubuntu -LinuxUser youruser -Root /home/youruser/code/Cool_Projects/Matt
  ```
  Launch **M.A.T.T.** from your Desktop or Start Menu whenever you leave home. Click/right-click the M.A.T.T. icon in the `^` taskbar tray to **Start / Stop M.A.T.T.**, **Free GPU VRAM now**, **Pair iPhone (Show QR)**, open **Voice & Hardware Setup**, or **Quit M.A.T.T. (Stop & Close)**.
- **macOS (appears in the top-right Menu Bar next to Wi-Fi/clock):**
  ```sh
  bash scripts/install-mac-menubar.sh
  ```
  Compiles `~/Applications/M.A.T.T..app` locally with `swiftc`. Open it from Spotlight when you want M.A.T.T. active; click the waveform icon in the top-right menu bar → **Quit M.A.T.T. (Stop & Close)** to stop the gateway and free all memory.
- **CLI control (any OS):**
  ```sh
  python3 -B -m gateway.control status
  python3 -B -m gateway.control start
  python3 -B -m gateway.control unload-vram   # free GPU VRAM without stopping
  python3 -B -m gateway.control stop          # stop gateway (0 MB VRAM/RAM)
  ```

Connect the iPhone and paired computer to your Tailscale network. Check `tailscale serve status` before using an available port for the private HTTPS endpoint.

```sh
tailscale serve --bg --https=9443 http://127.0.0.1:8794
```

Enter the private HTTPS address and pairing code in Settings. Restrict access to the intended devices in Tailscale. Keep the paired computer and WSL running during the pilot. [Tailscale Serve documentation](https://tailscale.com/docs/reference/tailscale-cli/serve)

To pair a new iPhone while the gateway is running, open a private WSL terminal in this repository and run `python3 -B -m gateway.server --show-token`. The command displays the existing pairing code.

For QR pairing, install `segno==1.6.6` in the gateway's Python environment on the computer and run `bash scripts/pair-computer.sh`. A private browser window displays a single-use QR for ten minutes. The command discovers the gateway's private Tailscale Serve address. On machines with another network setup, pass the private HTTPS address with `--address`.

In the updated app, choose **Settings → Scan computer QR**. With build 2, scan the same QR using the iPhone Camera, open the private page, and use **Copy address** and **Copy code** in M.A.T.T. Settings. A fresh QR replaces the previous unused one. Each successful scan or browser exchange creates a device credential. The computer generates the QR locally.

On Windows, the **Pair M.A.T.T.** desktop shortcut generates and opens a fresh QR with one double-click. To install it on another paired computer, place `scripts/install-pair-shortcut.ps1` and `scripts/pair-iphone.cmd` together in a local folder and run the installer with the WSL distribution, Linux user, checkout path, private state page path and private HTTPS origin. The shortcut contains only those computer settings. The QR expires after ten minutes.

## Voice and usage

The interface is in English. New dictation settings default to Spanish. Choose English or Spanish under **Settings → Dictation language**. Use the microphone, type a request, or choose a conversation in the list. **Cancel** on the AI tab closes the keyboard and keeps your unsent text. Set a private Turbo phrase if you want to request Turbo by voice. It applies to a single turn subject to the included allowance and model capabilities. The Usage screen shows the reported readings and reset times.

The paired WSL service lists repositories under `~/code` and conversation metadata available in the local provider clients. Filter **Conversations** by project or provider, or search for a repo or thread title. Selecting a discovered repo gives you a button to open a new Codex or Claude thread there. Name the project and thread aloud to resume it. “Continue this conversation” from the AI tab asks you to choose when the phone has no conversation in view.

The AI tab handles voice navigation and requests. “Hello Dalio” shows Trading conversations. “Pick up where we left off in AMT 2” opens that thread. Add “and test the latest strategy in 2025” to send just that instruction to the selected thread. The app asks you to choose if several threads fit. “Start a new thread” explicitly requests a new one. The microphone inside a conversation includes that conversation as context.

“Hello M.A.T.T.” opens the dispatcher in Jarvis’s voice. Each project announces its chosen thread in the assistant voice configured in Settings. “Call this thread AMT main” uses the same rename command as typing `/rename AMT main` inside the thread. Codex renames are verified against the original session. Claude and Antigravity names are stored in M.A.T.T.

“What is running and what is unread?” reads status from the paired gateway. “Open the AMT 2 conversation and tell me where we left off” asks the original provider for a fresh recap. “Notify me when AMT 2 is done” watches its current request. Settings can also enable automatic alerts for all AI requests.

### Adaptive local voice setup (`Minimal` / `Lite` / `Balanced` / `Studio`)

M.A.T.T. auto-detects your GPU, VRAM, CUDA architecture (including **RTX 50-series Blackwell `sm_120` → `cu128`**), and RAM, then recommends the best local voice profile for your computer. All profiles expose the same `/v1/transcribe` and `/v1/speak` endpoints, and the iPhone pipelines replies sentence-by-sentence for low time-to-first-audio.

| Profile | Target hardware | STT | TTS | Footprint |
| --- | --- | --- | --- | --- |
| **Minimal** | Any PC / zero downloads | iPhone on-device | Apple voices | 0 MB |
| **Lite (CPU)** | CPU-only PC / laptop / VPS | `faster-whisper small` INT8 | **Piper** (`es_ES` / `en_US`) | ~400 MB / 0 VRAM |
| **Balanced** | 4–8 GB NVIDIA GPU (e.g. GTX 1650) or Apple Silicon | `faster-whisper large-v3-turbo` INT8 | **Kokoro-82M** ONNX | ~1.5 GB / ~2.5 GB VRAM |
| **Studio** | 12+ GB NVIDIA GPU (e.g. RTX 5070 Ti 16 GB) | `faster-whisper large-v3-turbo` FP16 | **Qwen3-TTS 1.7B** (expressive `es-ES` & EN per persona) | ~5.5 GB / ~5.5 GB VRAM |

Run the interactive terminal wizard or open the visual localhost browser wizard:

```sh
# Interactive CLI (detects GPU/RAM, lets you choose profile, writes config.toml & installs)
python3 -B -m gateway.setup_wizard

# Or open the visual browser Setup Wizard at http://127.0.0.1:8797
python3 -B -m gateway.setup_wizard --web

# Or install a specific profile non-interactively (uses uv automatically if installed)
bash scripts/install-voice.sh --profile auto     # or minimal | lite | balanced | studio
```

For the **Balanced** profile (Kokoro-82M), install `espeak-ng` first (`sudo apt install -y espeak-ng`). Models stay resident between requests and unload automatically after 5 minutes of inactivity (`idle_unload_seconds` in `config.toml`) so VRAM and RAM stay free when idle.

Start the gateway using the voice virtualenv:

```sh
~/.local/state/matt/voice/venv/bin/python -B -m gateway.server
```

On the iPhone, open **Settings → Voice** and select:
- **Dictation → Automatic on PC** (uses `faster-whisper` automatically, falling back to `whisper.cpp` if only the legacy CLI is installed)
- **Reply voice → Local voice on PC** (uses the active PC TTS engine — Qwen3-TTS, Kokoro-82M, or Piper — with sentence pipelining and automatic fallback to Apple's on-device voices)

Legacy CPU-only fallback: if you prefer `whisper.cpp` (`ggml-base-q5_1.bin`) without Python ML dependencies, `bash scripts/install-whisper.sh` remains supported.

Say “Hola Dalio, quiero empezar una nueva conversación con Claude Opus 5.5 High” to open an empty Trading conversation with those preferences. From an open conversation, say “Cambia el modelo a Astra 6.2 y sube el esfuerzo a alto” in Codex, or “Cambia a Opus 5.5 con esfuerzo alto” in Claude. “Vuelve a automático” clears both settings. Start a new conversation to use another provider.

### Completion notifications

The WSL gateway sends alerts via Apple Push Notification service. It keeps delivery attempts on disk and retries temporary failures. The lock-screen message contains a generic status. Tapping the alert opens the associated thread over the paired connection.

Install the optional transport dependencies in the gateway's Python environment with `python -m pip install 'httpx[http2]' cryptography`. Set `MATT_APNS_CONFIG` to a private JSON file under the M.A.T.T. state directory, with `team_id`, `key_id`, `private_key` and `environment`. The key path is relative to that file. Use `production` for TestFlight. Keep the APNs key and this file outside Git and readable only by the gateway user. Update the user service to use the Python environment that contains these dependencies. [APNs provider requests](https://developer.apple.com/documentation/usernotifications/sending-notification-requests-to-apns)

### Optional CPU selector

The gateway can use [multilingual MiniLM](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2) to order up to five eligible conversations from the same project when the rules need clarification. It compares the request and titles locally, then releases the loaded weights. It has no provider credentials and the selected option still requires confirmation. The rules handle clear destinations and remain available if a model cannot run.

To prepare the tested x86 WSL build from the repository root, install the CPU runtime and download the pinned model once.

```sh
mkdir -p build/selector/model
python3 -m venv build/selector/venv
build/selector/venv/bin/python -m pip install numpy==2.5.5 onnxruntime==1.32.0 tokenizers==0.23.3
matt_weights=https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/ae06c001a2546bef168b9bf8f570ccb1a16aaa27
curl -fLsS "$matt_weights/tokenizer.json" -o build/selector/model/tokenizer.json
curl -fLsS "$matt_weights/onnx/model_quint8_avx2.onnx" -o build/selector/model/model.onnx
sha256sum -c <<'CHECKSUMS'
98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f  build/selector/model/model.onnx
2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8  build/selector/model/tokenizer.json
CHECKSUMS
```

Use the following command as the gateway process when running the paired iPhone build that understands project navigation.

```sh
build/selector/venv/bin/python -B -m gateway.server --selector-embeddings build/selector/model
```

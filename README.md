# M.A.T.T.

**Much Above Typical Tech** · Modular Artificial Thinking & Tasking

M.A.T.T. is a native iPhone app for working with coding agents on your computer. A voice request can reopen an existing conversation, start a new one in the right repository, or report what is still running. The app preserves the original session so you can switch devices and pick up the work in context.

> “Resume the Apple login in BuildApp.”  
> M.A.T.T. finds the existing thread and asks you to choose if more than one matches.

## The app in action

**Talk** · **Find a thread** · **Read a reply** · **Check usage**

<p align="center">
  <a href="docs/screenshots/voice.png"><img src="docs/screenshots/voice.png" width="154" alt="M.A.T.T. listening, with the audio ring around the microphone"></a>
  <a href="docs/screenshots/conversations.png"><img src="docs/screenshots/conversations.png" width="154" alt="Conversation list with project and provider filters"></a>
  <a href="docs/screenshots/thread.png"><img src="docs/screenshots/thread.png" width="154" alt="A Trading thread with a completed reply and its model and effort"></a>
  <a href="docs/screenshots/usage.png"><img src="docs/screenshots/usage.png" width="154" alt="Five-hour and weekly usage for Codex, Claude, and Gemini"></a>
</p>

*iPhone simulator captures of the TestFlight pilot with fictional conversations and usage. Select a screen to enlarge it.*

## What it does

- **Voice and text.** Dictate, edit, or type a request. The iPhone can transcribe on-device. In the pilot, **Automatic on PC** uses Whisper to detect Spanish or English on the paired computer. The audio ring responds to the microphone, and dictation can finish when you pause.
- **Conversation continuity.** Search and pin threads, browse by repository and provider, and resume supported Codex and Claude Code sessions by their original IDs. The pilot lets you open a thread by voice or send a follow-up to it. An explicit request to start a new conversation can open an empty thread without spending a model turn.
- **Model and effort controls.** In the pilot, say “Hola Dalio, quiero empezar una nueva conversación con Claude Opus 5.5 High” to choose a project, provider, model, and effort in one request. You can also change the model or effort for future turns within an open thread. A change of provider uses a new conversation. The thread also supports commands such as `/rename` and `/model`.
- **Profiles and replies.** Jarvis, Roberto, Dalio, and Solete represent different workspaces. Each profile has its own voice. Listen to a reply on demand or enable automatic reading in the open conversation. The pilot can send a completion notification that opens the corresponding thread.
- **Usage and recovery.** See the five-hour and weekly windows when readings are available. An optional Turbo phrase applies to one compatible turn. If the connection drops during submission, the app looks up the original request before retrying.

| Provider | Pilot support |
| --- | --- |
| Codex | Start or resume supported sessions in a read-only workspace. |
| Claude Code CLI | Start or resume supported sessions with tools disabled and verified subscription access. |
| Gemini / Antigravity | Discover existing conversations. Sending requests is still in development. |

## Choose a more natural voice

1. On the iPhone, go to **Settings → Accessibility → Read & Speak → Voices**. Download an **Enhanced** or **Premium** voice in your language. On some iOS versions the section is called **Spoken Content**. [Apple’s voice guide](https://support.apple.com/en-us/111798)
2. In **M.A.T.T. → Settings → Voice**, choose the voice for your assistant. For Roberto, try **Carlos (Enhanced)** or **Jorge (Enhanced)** in Spanish, or **Gordon (Enhanced)** in English, if listed. Use the speaker button to preview it. In PC dictation mode, change **Voice preview language** to switch the list between Spanish and English.
3. Dictation and playback have separate settings. You can keep Whisper for input and use the downloaded iPhone voice for replies. The app lists the voices iOS makes available to it.

An upcoming app revision prioritizes installed **Premium** and **Enhanced** voices in automatic mode and keeps your manual choice when it matches the language.

## How it works

The **SwiftUI client** connects over private HTTPS on Tailscale to a **Python gateway** on the paired computer. Pairing uses a one-time QR code in the pilot, and the iPhone keeps its credential in Keychain. The gateway indexes local provider sessions and keeps request receipts in SQLite. Queues are scoped to conversations so different threads can progress independently.

Clear commands are resolved by rules on the PC. An optional local MiniLM model can rank similar threads when the destination is ambiguous. Local routing and Whisper transcription consume no provider quota. Once a task is dispatched, the selected coding agent processes the request under its own access and data policies.

## Try it or review the source

- **Public preview.** Open [`ios/Jarvis.xcodeproj`](ios/Jarvis.xcodeproj/project.pbxproj) in Xcode on a Mac with an iPhone simulator. Run `bash scripts/capture-ios.sh` to capture the sample flows using fictional data and no AI credentials.
- **Internal TestFlight pilot.** Install by invitation and pair your own computer to use real conversations. The current gateway setup targets WSL on Windows and expects an authenticated provider CLI, the model selector, and the usage monitor. The pilot includes newer features than this public preview. [Local setup](docs/SETUP.md)
- **Validation.** The project includes gateway tests for routing, duplicate submissions, pairing, and conversation recovery, plus native builds and screenshots in CI. Run the gateway checks with `python3 -B -m unittest discover -s tests -v`.

[iPhone source](ios/Jarvis/) · [Gateway](gateway/) · [Design decisions](DESIGN.md) · [Project memory](.memory/README.md) · [Beads](.beads/README.md)

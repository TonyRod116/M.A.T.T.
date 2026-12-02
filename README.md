# M.A.T.T.

**Much Above Typical Tech**  
*Modular Artificial Thinking & Tasking, according to engineering. Marketing was allowed one revision.*

**M.A.T.T. is an iPhone remote for the coding agents already running on your computer.** Tap the mic and say “Resume the Apple login in BuildApp.” M.A.T.T. looks for the original conversation, lets you check the destination, and picks up there. If two threads fit, it asks. We call this a feature. Everyone else calls it manners.

## Meet M.A.T.T.

From left to right: **Talk**, **Find a thread**, **Read a reply**, and **Check usage**.

<p align="center">
  <a href="docs/screenshots/voice.png"><img src="docs/screenshots/voice.png" width="154" alt="M.A.T.T. listening, with the audio ring around the microphone"></a>
  <a href="docs/screenshots/conversations.png"><img src="docs/screenshots/conversations.png" width="154" alt="Conversation list with project and provider filters"></a>
  <a href="docs/screenshots/thread.png"><img src="docs/screenshots/thread.png" width="154" alt="A Trading thread with a completed reply and its model and effort"></a>
  <a href="docs/screenshots/usage.png"><img src="docs/screenshots/usage.png" width="154" alt="Five-hour and weekly usage for Codex, Claude, and Gemini"></a>
</p>

<i>iPhone simulator captures from the TestFlight pilot, with fictional conversations and usage. Click any screen to enlarge it.</i>

## What you can do

- **Talk or type.** Dictate in English or Spanish, edit your request, or write it from scratch.
- **Find the right thread.** Search and pin conversations by project and provider. Continue a Codex or Claude Code CLI session using its original ID, so the agent keeps the context you already gave it.
- **Check progress and usage.** See request status, listen to replies, and check the five-hour and weekly windows when verified readings are available.
- **Recover from a disconnect.** M.A.T.T. checks the original receipt when delivery is uncertain. That helps prevent a retry from firing off the same task twice.

Antigravity sessions can appear in the conversation list. Sending to them is still in development. Codex tasks run in a read-only workspace in the pilot. Claude Code runs with tools disabled and requires verified subscription access.

## Try it

**From this repository.** Open [`ios/Jarvis.xcodeproj`](ios/Jarvis.xcodeproj/project.pbxproj) in Xcode on a Mac with an iPhone simulator. The project targets iOS 17 and later. The included capture script runs preview scenes with fictional conversations. You can inspect the interface without connecting an AI account.

```bash
bash scripts/capture-ios.sh
```

**On an iPhone.** The newer pilot is distributed by invitation through TestFlight. To work with real conversations, pair the app with your own computer running the Python gateway. The current setup targets WSL on Windows and expects an authenticated provider CLI, the model selector, and the usage monitor. Setup still requires some configuration. [Local setup guide](docs/SETUP.md)

The TestFlight pilot is ahead of this public preview. It adds QR pairing, optional PC dictation with Whisper, completion notifications, and a broader local conversation catalog. The next voice update adds commands like **“Hola Dalio, quiero empezar una nueva conversación con Claude Opus 5.5 High.”** That opens a Trading thread with the requested settings. The provider starts work when you send the first task.

## Where the data goes

The iPhone talks to the paired computer over private HTTPS on Tailscale. The gateway searches your available sessions and stores request history locally. In the pilot’s **Automatic on PC** mode, Whisper transcribes on the computer and detects English or Spanish. Python rules handle clear commands. The pilot can use MiniLM on the PC’s CPU to rank similar threads. Neither local transcription nor routing uses provider quota. When you send a task, the selected coding agent processes the request under its own permissions and data policies.

A TestFlight invitation gives someone the app. Each tester should pair their own computer or use an isolated demo workspace.

## Explore the code

- [iPhone app](ios/Jarvis/) · SwiftUI, conversation UI, and voice
- [Python gateway](gateway/) · Conversation discovery, routing, and request tracking
- [Design notes](DESIGN.md) · Interface decisions and references
- [Beads](.beads/README.md) · [Project memory](.memory/README.md) · [Agent instructions](AGENTS.md)

Run gateway checks with `python3 -B -m unittest discover -s tests -v`.

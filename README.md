# M.A.T.T.

**Much Above Typical Tech**

*Modular Artificial Thinking & Tasking, according to engineering. Marketing was allowed one revision.*

Put a microphone in front of your coding agents. Say “Resume the Apple login in BuildApp,” and M.A.T.T. sends the request to that conversation. If there are two plausible threads, it asks which one. An unsettling amount of engineering went into making that sound like basic manners.

## What it does

- A native SwiftUI iPhone app with on-device dictation, a text composer, and a searchable conversation list. The interface is in English. English and Spanish dictation are available in Settings.
- A private Python gateway that discovers supported local conversations, resumes Codex and Claude CLI by their original IDs, and keeps project histories separate.
- An optional Turbo phrase for one turn, subject to a verified included allowance. Antigravity sessions can appear in the catalog. Sending to them is still in development.
- Local receipts for interrupted requests. If delivery is uncertain, M.A.T.T. checks the existing request before creating another one. Even the computer has learned to check whether it actually pressed Send.

## Run the checks

```sh
python3 -B -m unittest discover -s tests -v
```

For the iPhone preview, open `ios/Jarvis.xcodeproj` in Xcode with an installed iPhone simulator, or run:

```sh
bash scripts/capture-ios.sh
```

The preview uses fictional conversations. For real sessions, pair the phone with the gateway over private HTTPS on Tailscale. The gateway currently expects locally installed, authenticated coding clients, a local quota monitor, a model-routing script, and the configured project paths. See the [setup guide](docs/SETUP.md) before wiring up your own workspace.

## Where things live

| Component | Path |
| --- | --- |
| Native phone app | [ios/Jarvis](ios/Jarvis/) |
| Python gateway and conversation routing | [gateway](gateway/) |
| Simulator and release workflows | [Workflows](.github/workflows/) · [Codemagic](codemagic.yaml) |
| Development tasks and project memory | [Beads](.beads/README.md) · [Memory](.memory/README.md) |
| Agent instructions | [AGENTS.md](AGENTS.md) |

One microphone. Several opinions. No committee meeting required.

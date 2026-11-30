# Local setup

The SwiftUI app uses iOS 17 or later. To preview the interface in an iPhone simulator, use Xcode or run `bash scripts/capture-ios.sh` on a Mac. The preview scenes use fictional data.

## Private gateway

The gateway listens on the paired computer at `127.0.0.1:8794`. It expects the authenticated Codex CLI at `~/.local/bin/codex`, the local routing script at `~/litellm/ai_route.py`, and the local usage monitor at `127.0.0.1:8787/snapshot`. The project directories are configured near the entry point in [gateway/server.py](../gateway/server.py). This checkout does not contain the companion projects or your provider sessions.

Private state lives under `~/.local/state/matt`. The included [systemd user service](../ops/matt-local.service) describes a WSL installation. Adjust its working directory to match your checkout. To start manually, retrieve the pairing code in a private terminal and then start the service.

```sh
python3 -B -m gateway.server --show-token
python3 -B -m gateway.server
```

Connect the iPhone and paired computer to your Tailscale network. Check `tailscale serve status` before using an available port for the private HTTPS endpoint.

```sh
tailscale serve --bg --https=9443 http://127.0.0.1:8794
```

Enter the private HTTPS address and pairing code in Settings. Restrict access to the intended devices in Tailscale. Keep the paired computer and WSL running during the pilot. [Tailscale Serve documentation](https://tailscale.com/docs/reference/tailscale-cli/serve)

## Voice and usage

English is the default interface and dictation language. Settings offers English and Spanish dictation. Use the microphone, type a request, or choose the conversation in the list. Set a private Turbo phrase if you want to request Turbo by voice. It applies to a single turn subject to the included allowance and model capabilities. The Usage screen shows the reported readings and reset times.

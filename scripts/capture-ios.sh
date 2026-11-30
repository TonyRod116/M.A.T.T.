#!/bin/bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
output="$root/build/preview"
mkdir -p "$output/screenshots"

sdk="$(xcrun --sdk iphonesimulator --show-sdk-version)"
device="$(xcrun simctl list devices available --json | python3 -c '
import json, sys
groups = json.load(sys.stdin)["devices"]
version = lambda value: tuple(int(part) for part in value.replace("-", ".").split("."))
sdk = version(sys.argv[1])
keys = sorted(
    (key for key in groups if ".iOS-" in key and version(key.split(".iOS-")[1]) <= sdk),
    key=lambda key: version(key.split(".iOS-")[1]),
    reverse=True,
)
choices = [(key, device) for key in keys for device in groups[key]
           if device.get("isAvailable", True) and device["name"].startswith("iPhone")]
if not choices:
    raise SystemExit("No iPhone simulator runtime compatible with this Xcode")
runtime, device = next((choice for choice in choices if choice[1]["name"] in {"iPhone 16", "iPhone 17"}), choices[0])
print(device["name"], runtime.split(".iOS-")[1], file=sys.stderr)
print(device["udid"])
' "$sdk")"

xcrun simctl boot "$device" || true
xcodebuild -version
xcodebuild -project ios/Jarvis.xcodeproj -scheme Jarvis -configuration Debug \
  -destination "id=$device" -derivedDataPath "$output/DerivedData" \
  CODE_SIGNING_ALLOWED=NO SWIFT_ACTIVE_COMPILATION_CONDITIONS=DEBUG build
xcrun simctl bootstatus "$device" -b

app="$output/DerivedData/Build/Products/Debug-iphonesimulator/Jarvis.app"
bundle_id=com.tonirod.jarvispersonal
xcrun simctl install "$device" "$app"
xcrun simctl status_bar "$device" override --time "09:41" --dataNetwork wifi \
  --wifiMode active --wifiBars 3 --cellularMode active --cellularBars 4 \
  --batteryState unplugged --batteryLevel 100
for scene in jarvis conversations clarification roberto trading rato quotas onboarding; do
  xcrun simctl launch --terminate-running-process "$device" "$bundle_id" "--jarvis-capture=$scene"
  sleep 2
  xcrun simctl io "$device" screenshot "$output/screenshots/$scene.png"
done

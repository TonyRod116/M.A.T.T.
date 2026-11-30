#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

: "${MATT_APPLE_ID:?Set the verified App Store Connect app ID in Codemagic.}"
: "${MATT_APPLE_TEAM_ID:?Set the authorized Apple Developer team ID in Codemagic.}"
[[ $MATT_APPLE_ID =~ ^[0-9]+$ && $MATT_APPLE_TEAM_ID =~ ^[A-Z0-9]{10}$ ]] || {
    printf 'Invalid Apple app or team identifier.\n' >&2
    exit 2
}

project=ios/Jarvis.xcodeproj
bundle_id="$(awk -F ' = ' '$1 == "PRODUCT_BUNDLE_IDENTIFIER" {print $2}' ios/Jarvis.xcconfig)"
version="$(awk -F ' = ' '$1 == "MARKETING_VERSION" {print $2}' ios/Jarvis.xcconfig)"
output="$PWD/build/testflight"
mkdir -p "$output/ipa"
export_options="$output/export-options.plist"
archive="$output/MATT.xcarchive"

app-store-connect apps get "$MATT_APPLE_ID" --json | python3 -B -c '
import json
import sys

record = json.load(sys.stdin)
app = record.get("data", record)
attributes = app.get("attributes", app)
if str(app.get("id")) != sys.argv[1] or attributes.get("bundleId") != sys.argv[2]:
    raise SystemExit("The App Store Connect record does not match the expected app.")
' "$MATT_APPLE_ID" "$bundle_id"

latest="$(app-store-connect get-latest-testflight-build-number --all-versions "$MATT_APPLE_ID")"
if [[ -z "$latest" || "$latest" == None ]]; then latest=0; fi
[[ $latest =~ ^[0-9]+$ ]] || { printf 'Unexpected TestFlight build number: %s\n' "$latest" >&2; exit 1; }
next_build="$((10#$latest + 1))"

xcode-project use-profiles --project "$project" --export-options-plist "$export_options" \
    --custom-export-options='{"testFlightInternalTestingOnly":true}'
test "$(/usr/libexec/PlistBuddy -c 'Print :testFlightInternalTestingOnly' "$export_options")" = true
xcodebuild -project "$project" -scheme Jarvis -configuration Release -destination 'generic/platform=iOS' \
    -archivePath "$archive" CURRENT_PROJECT_VERSION="$next_build" archive
xcodebuild -exportArchive -archivePath "$archive" -exportPath "$output/ipa" -exportOptionsPlist "$export_options"

shopt -s nullglob
packages=("$output/ipa/"*.ipa)
if (( ${#packages[@]} != 1 )); then
    printf 'The export must contain exactly one IPA.\n' >&2
    exit 1
fi
ipa="${packages[0]}"
audit="$(mktemp -d "${TMPDIR:-/tmp}/matt-ipa.XXXXXX")"
trap 'rm -r -- "$audit"' EXIT
ditto -x -k "$ipa" "$audit"
apps=("$audit/Payload/"*.app)
if (( ${#apps[@]} != 1 )); then
    printf 'The IPA must contain exactly one iPhone app.\n' >&2
    exit 1
fi
app="${apps[0]}"
codesign --verify --deep --strict "$app"
signature="$(codesign -dvv "$app" 2>&1)"
grep -qx "TeamIdentifier=$MATT_APPLE_TEAM_ID" <<< "$signature"
security cms -D -i "$app/embedded.mobileprovision" -o "$audit/profile.plist"

python3 -B - "$app/Info.plist" "$audit/profile.plist" "$bundle_id" "$version" "$next_build" "$MATT_APPLE_TEAM_ID" <<'PY'
import plistlib
import sys

info_path, profile_path, bundle_id, version, build, team = sys.argv[1:]
with open(info_path, "rb") as stream:
    app = plistlib.load(stream)
with open(profile_path, "rb") as stream:
    profile = plistlib.load(stream)

def require(condition, message):
    if not condition:
        raise SystemExit(message)

require(app["CFBundleIdentifier"] == bundle_id, "Unexpected bundle identifier.")
require(app["CFBundleShortVersionString"] == version, "Unexpected marketing version.")
require(app["CFBundleVersion"] == build, "Unexpected build number.")
require(team in profile["TeamIdentifier"], "Unexpected provisioning team.")
entitlements = profile["Entitlements"]
require(entitlements["application-identifier"].partition(".")[2] == bundle_id, "Unexpected application entitlement.")
require(entitlements.get("get-task-allow") is False, "The IPA has a development entitlement.")
print(f"Verified {bundle_id} {version} ({build}) for Apple team {team}.")
PY

shasum -a 256 "$ipa" > "$output/ipa.sha256"

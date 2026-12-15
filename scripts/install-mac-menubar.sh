#!/usr/bin/env bash
# Compiles the native zero-dependency macOS Menu Bar app into ~/Applications/M.A.T.T..app.
# Appears in the top-right macOS menu bar (equivalent to the Windows ^ system tray).
# Launch when going out; choose "Quit M.A.T.T. (Stop & Close)" to stop the gateway & free all memory.
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
    printf 'This script is for macOS. On Windows, use scripts/install-tray-shortcut.ps1.\n' >&2
    exit 1
fi

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
app_dir="$HOME/Applications/M.A.T.T..app"
contents="$app_dir/Contents"
macos_dir="$contents/MacOS"
mkdir -p "$macos_dir"

swiftc -O "$repo_root/scripts/matt-menubar.swift" -framework AppKit -o "$macos_dir/matt-menubar-bin"

cat >"$macos_dir/MATTMenuBar" <<EOF
#!/usr/bin/env bash
export MATT_REPO_ROOT="$repo_root"
exec "\$(dirname "\$0")/matt-menubar-bin" --start "\$@"
EOF
chmod 755 "$macos_dir/MATTMenuBar"

cat >"$contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>MATTMenuBar</string>
    <key>CFBundleIdentifier</key>
    <string>com.tonirod.matt.menubar</string>
    <key>CFBundleName</key>
    <string>M.A.T.T.</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>0.1.0</string>
    <key>LSUIElement</key>
    <true/>
</dict>
</plist>
EOF

printf 'Installed macOS Menu Bar app at %s\n' "$app_dir"
printf 'Open it from Spotlight or ~/Applications whenever you want M.A.T.T. running.\n'
printf 'Click the waveform icon in the top-right menu bar -> "Quit M.A.T.T. (Stop & Close)" to shut it down cleanly.\n'

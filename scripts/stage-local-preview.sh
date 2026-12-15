#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
target="$root/build/preview/local-showcase"
mkdir -p "$target"
cp "$root/preview/"{app.js,styles.css} "$target/"
mkdir -p "$target/icons"
cp -R "$root/preview/icons/." "$target/icons/"
cp "$root/ios/Jarvis/Assets.xcassets/BuildAppMark.imageset/BuildAppMark.png" "$target/buildapp.png"
cp "$root/ios/Jarvis/Assets.xcassets/MattMark.imageset/MattMark.png" "$target/general.png"
cp "$root/ios/Jarvis/Assets.xcassets/RatoMark.imageset/RatoMark.png" "$target/rato.png"
cp "$root/ios/Jarvis/Assets.xcassets/TradingMark.imageset/TradingMark.png" "$target/trading.png"
if [[ -f "$target/index.html" && ! -f "$target/original-screens.html" ]]; then
    cp "$target/index.html" "$target/original-screens.html"
fi
if [[ -f "$target/original-screens.html" ]]; then
    sed -i 's/href="demo.html"/href=".\/"/g' "$target/original-screens.html"
fi
version=$(sed -n 's/^MARKETING_VERSION = \([0-9.]*\)$/\1/p' "$root/ios/Jarvis.xcconfig")
build=$(sed -n 's/^CURRENT_PROJECT_VERSION = \([0-9.]*\)$/\1/p' "$root/ios/Jarvis.xcconfig")
sed -e "s/@MATT_VERSION@/${version:-—}/g" -e "s/@MATT_BUILD@/${build:-—}/g" \
    "$root/preview/index.html" >"$target/index.next"
if [[ ! -f "$target/original-screens.html" ]]; then
    sed -i '/class="quiet previous-screens"/d' "$target/index.next"
fi
mv "$target/index.next" "$target/index.html"
printf '%s\n' "$target"

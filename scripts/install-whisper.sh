#!/usr/bin/env bash
set -euo pipefail
umask 077

state="${1:-$HOME/.local/state/matt}"
target="$state/whisper"
mkdir -p "$target"
work=$(mktemp -d "$target/.install.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

if command -v cmake >/dev/null; then
    cmake_cmd=(cmake)
elif command -v uvx >/dev/null; then
    cmake_cmd=(uvx --from cmake==4.2.0 cmake)
else
    printf '%s\n' 'Install CMake or uv before running this script.' >&2
    exit 1
fi

version=1.9.6
model=ggml-base-q5_1.bin
model_sha=422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898
if [[ ! -f "$target/$model" ]] || ! (cd "$target" && printf '%s  %s\n' "$model_sha" "$model" | sha256sum --status -c); then
    curl --fail --silent --show-error --location --retry 2 --max-time 300 \
        "https://huggingface.co/ggerganov/whisper.cpp/resolve/f281eb45af861ab5e5297d23694b7d46e090c02c/$model?download=true" \
        -o "$work/$model"
    (cd "$work" && printf '%s  %s\n' "$model_sha" "$model" | sha256sum -c)
    mv -f "$work/$model" "$target/$model"
fi

curl --fail --silent --show-error --location --retry 2 --max-time 90 \
    "https://codeload.github.com/ggml-org/whisper.cpp/tar.gz/refs/tags/v$version" -o "$work/source.tar.gz"
tar -xzf "$work/source.tar.gz" -C "$work"
"${cmake_cmd[@]}" -S "$work/whisper.cpp-$version" -B "$work/build" \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DWHISPER_BUILD_TESTS=OFF \
    -DGGML_CUDA=OFF -DGGML_VULKAN=OFF
"${cmake_cmd[@]}" --build "$work/build" --config Release --target whisper-cli --parallel 3
install -m 700 "$work/build/bin/whisper-cli" "$work/whisper-cli"
"$work/whisper-cli" --help >"$work/help.txt" 2>&1
grep -q -- '--no-gpu' "$work/help.txt"
mv -f "$work/whisper-cli" "$target/whisper-cli"
printf 'Whisper installed in %s\n' "$target"

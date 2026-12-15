#!/usr/bin/env bash
# Adaptive local voice installer for M.A.T.T.
# Supports 4 hardware profiles:
#   minimal  - 0 MB extra (iPhone on-device dictation + Apple voices)
#   lite     - CPU-only (~400 MB): faster-whisper small INT8 + Piper (es_ES / en_US)
#   balanced - 4-8 GB GPU / Apple Silicon (~1.5 GB): faster-whisper large-v3-turbo INT8 + Kokoro-82M
#   studio   - 12+ GB NVIDIA GPU (~5.5 GB): faster-whisper large-v3-turbo FP16 + Qwen3-TTS 1.7B (auto cu128 for RTX 50xx Blackwell)
#
# Usage:
#   bash scripts/install-voice.sh                     # auto-detect hardware & install recommended profile
#   bash scripts/install-voice.sh --profile studio    # install Studio profile (e.g. RTX 5070 Ti)
#   bash scripts/install-voice.sh --profile lite      # install CPU-only Lite profile
#   bash scripts/install-voice.sh --state /custom/dir # custom M.A.T.T. state directory
set -euo pipefail
umask 077

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
state="$HOME/.local/state/matt"
profile="auto"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --profile)
            profile="${2:?Missing value for --profile}"
            shift 2
            ;;
        --state)
            state="${2:?Missing value for --state}"
            shift 2
            ;;
        -h|--help)
            sed -n '2,14p' "$0"
            exit 0
            ;;
        *)
            # Backwards compatibility: positional state directory
            state="$1"
            shift
            ;;
    esac
done

mkdir -p "$state"
meta_json="$(PYTHONPATH="$repo_root" python3 -B -m gateway.setup_wizard --state "$state" --profile "$profile" --config-only --json)"
resolved_profile="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["profile"])' "$meta_json")"
is_blackwell="$(python3 -c 'import json, sys; print("1" if json.loads(sys.argv[1])["hardware"]["is_blackwell"] else "0")' "$meta_json")"
vram_mb="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["hardware"]["vram_mb"])' "$meta_json")"
stt_model="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["spec"]["stt_model"])' "$meta_json")"

printf 'M.A.T.T. Voice Installer — Profile: %s (VRAM: %s MiB, Blackwell: %s)\n' \
    "$resolved_profile" "$vram_mb" "$is_blackwell"

if [[ "$resolved_profile" == "minimal" ]]; then
    printf 'Minimal profile configured in %s/config.toml. No PC voice packages required.\n' "$state"
    exit 0
fi

voice_dir="$state/voice"
venv="$voice_dir/venv"
mkdir -p "$voice_dir/whisper-cache" "$voice_dir/kokoro" "$voice_dir/piper" "$voice_dir/qwen3-cache"

if [[ "$resolved_profile" == "balanced" ]] && ! command -v espeak-ng >/dev/null 2>&1; then
    printf 'Note: espeak-ng is recommended for Kokoro phonemization (sudo apt install -y espeak-ng).\n' >&2
fi

# Recreate venv if an older Python (<3.11) was previously created (gateway needs 3.11+, onnxruntime needs 3.11+).
if [[ -x "$venv/bin/python" ]] && ! "$venv/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
    printf 'Existing voice venv uses Python <3.11; recreating with Python 3.12...\n'
    rm -rf "$venv"
fi

# Prefer uv for 10x faster environment creation and installs when available.
if command -v uv >/dev/null 2>&1; then
    [[ -x "$venv/bin/python" ]] || uv venv --python 3.12 "$venv"
    pip_install() { uv pip install --python "$venv/bin/python" "$@"; }
else
    [[ -x "$venv/bin/python" ]] || python3 -m venv "$venv"
    "$venv/bin/python" -m pip install --upgrade pip
    pip_install() { "$venv/bin/python" -m pip install "$@"; }
fi

# Base gateway + STT packages shared across lite / balanced / studio.
pip_install \
    "faster-whisper>=1.1.0" \
    "onnxruntime>=1.20.0" \
    "numpy>=1.26.0" \
    "segno==1.6.6" \
    "httpx[http2]" \
    "cryptography"

download_if_missing() {
    local url="$1"
    local dest="$2"
    if [[ ! -s "$dest" ]]; then
        printf 'Downloading %s...\n' "$(basename "$dest")"
        curl --fail --silent --show-error --location --retry 2 --max-time 300 "$url" -o "$dest.tmp"
        mv -f "$dest.tmp" "$dest"
    fi
}

install_kokoro() {
    pip_install "kokoro-onnx>=0.4.7"
    local kokoro_base="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
    download_if_missing "$kokoro_base/kokoro-v1.0.onnx" "$voice_dir/kokoro/kokoro-v1.0.onnx"
    download_if_missing "$kokoro_base/voices-v1.0.bin" "$voice_dir/kokoro/voices-v1.0.bin"
}

install_piper() {
    pip_install "piper-tts>=1.2.0"
    local piper_base="https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0"
    download_if_missing "$piper_base/es/es_ES/davefx/medium/es_ES-davefx-medium.onnx" "$voice_dir/piper/es_ES-davefx-medium.onnx"
    download_if_missing "$piper_base/es/es_ES/davefx/medium/es_ES-davefx-medium.onnx.json" "$voice_dir/piper/es_ES-davefx-medium.onnx.json"
    download_if_missing "$piper_base/en/en_US/lessac/medium/en_US-lessac-medium.onnx" "$voice_dir/piper/en_US-lessac-medium.onnx"
    download_if_missing "$piper_base/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json" "$voice_dir/piper/en_US-lessac-medium.onnx.json"
}

install_qwen3() {
    if [[ "$is_blackwell" == "1" ]]; then
        printf 'Blackwell GPU (RTX 50-series / sm_120) detected — installing PyTorch with CUDA 12.8 (cu128)...\n'
        pip_install torch torchaudio --index-url https://download.pytorch.org/whl/cu128
    else
        printf 'Installing PyTorch with CUDA 12.4 (cu124)...\n'
        pip_install torch torchaudio --index-url https://download.pytorch.org/whl/cu124
    fi
    pip_install "qwen-tts" "soundfile"
}

case "$resolved_profile" in
    lite)
        install_piper
        ;;
    balanced)
        if [[ "$vram_mb" -gt 0 ]]; then
            printf 'NVIDIA GPU detected — installing CUDA runtime libraries for CTranslate2...\n'
            pip_install "nvidia-cublas-cu12" "nvidia-cudnn-cu12" || true
        fi
        install_kokoro
        ;;
    studio)
        pip_install "nvidia-cublas-cu12" "nvidia-cudnn-cu12" || true
        install_qwen3
        install_kokoro
        ;;
esac

if [[ -n "$stt_model" ]]; then
    printf 'Pre-warming faster-whisper %s cache (first download only)...\n' "$stt_model"
    "$venv/bin/python" -c "
from faster_whisper import WhisperModel
import os
cache = os.path.expanduser('$voice_dir/whisper-cache')
WhisperModel('$stt_model', device='cpu', compute_type='int8', download_root=cache)
print('faster-whisper $stt_model ready in', cache)
"
fi

printf '\nProfile "%s" installed in %s\n' "$resolved_profile" "$voice_dir"
printf 'Configuration saved to %s/config.toml\n' "$state"
printf 'Start M.A.T.T. using: %s/bin/python -B -m gateway.server\n' "$venv"

#!/usr/bin/env python3
"""Validate Tony AI local multimedia pipelines & DeepSeek readiness via M.A.T.T.'s LocalAIBridge.

Usage:
  python3 -B scripts/validate-local-ai.py --status
  python3 -B scripts/validate-local-ai.py --run imagen,editar,hablar,hyperframes
  python3 -B scripts/validate-local-ai.py --benchmark-deepseek
"""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gateway.config import load_config
from gateway.local_bridge import LocalAIBridge, LocalBridgeError


DEFAULT_CASES = {
    "imagen": ("imagen", "Crea una imagen minimalista de un faro junto al mar al amanecer."),
    "editar": ("editar", "Aplica un tono azul cian nocturno suave a esta imagen."),
    "hablar": ("hablar", "Lée en voz alta: Sistema local de M.A.T.T. verificado correctamente."),
    "musica": ("musica", "Compón una pista instrumental electrónica tranquila de 15 segundos."),
    "video": ("video", "Genera un plano corto y sereno de nubes moviéndose sobre montañas."),
    "ltx": ("ltx", "Genera un clip corto con sonido de lluvia suave en una ventana."),
    "hyperframes": ("hyperframes", 'Crea un montaje de 4 segundos con título "M.A.T.T." y subtítulo "Estudio local".'),
}


def load_bridge() -> LocalAIBridge:
    state_dir = Path.home() / ".local" / "state" / "matt"
    cfg = load_config(state_dir)
    if not cfg.local_ai.bridge_url:
        raise SystemExit("Local AI bridge_url is not configured in ~/.local/state/matt/config.toml.")
    return LocalAIBridge(cfg.local_ai.bridge_url, results_dir=cfg.local_ai.results_dir)


def main():
    parser = argparse.ArgumentParser(description="Validate local AI pipelines and DeepSeek readiness.")
    parser.add_argument("--status", action="store_true", help="Print live readiness of local models & DeepSeek.")
    parser.add_argument("--run", default="", help="Comma-separated multimedia modes to run live (e.g. imagen,editar,hablar,ltx,video,musica,hyperframes).")
    parser.add_argument("--benchmark-deepseek", action="store_true", help="Benchmark DeepSeek 4.1 once download is 100% ready.")
    parser.add_argument("--release-after", action="store_true", help="Call POST /liberar after validation to free GPU VRAM.")
    args = parser.parse_args()

    bridge = load_bridge()
    st = bridge.status()
    if not st.get("available"):
        raise SystemExit("Tony AI local is offline on configured bridge_url.")

    models = st.get("models") or {}
    summary = {
        "available": True,
        "hermes": st.get("hermes"),
        "busy": st.get("busy"),
        "ready_count": st.get("ready_count"),
        "total_count": st.get("total_count"),
        "deepseek": st.get("deepseek") or ({"ready": True} if (models.get("deepseek") or {}).get("ready") else {"ready": False}),
        "media_ready": {k: bool((models.get(k) or {}).get("ready")) for k in ("imagen", "editar", "video", "ltx", "musica", "hablar")},
    }
    print("STATUS:", json.dumps(summary, ensure_ascii=False))

    if args.benchmark_deepseek:
        if not (models.get("deepseek") or {}).get("ready"):
            print("DEEPSEEK_PENDING:", json.dumps(summary["deepseek"], ensure_ascii=False))
        else:
            t0 = time.monotonic()
            reply = bridge.run_chat(
                "Responde en una sola frase qué es la volatilidad implícita.",
                chat_id="matt-deepseek-bench",
                mode="deepseek",
                profile="fast",
                timeout=600.0,
            )
            print("DEEPSEEK_BENCH:", json.dumps({
                "ok": bool(reply.answer),
                "elapsed_s": round(time.monotonic() - t0, 1),
                "speed_tps": reply.speed,
                "answer_len": len(reply.answer),
            }, ensure_ascii=False))

    modes = [m.strip().lower() for m in args.run.split(",") if m.strip()]
    last_png: Path | None = None
    results = []
    for key in modes:
        if key not in DEFAULT_CASES:
            results.append({"case": key, "ok": False, "error": "unknown_case"})
            continue
        mode, prompt = DEFAULT_CASES[key]
        attach = last_png if key == "editar" else None
        if key == "editar" and attach is None:
            results.append({"case": key, "ok": False, "error": "run imagen before editar to supply input PNG"})
            continue
        t0 = time.monotonic()
        try:
            reply = bridge.run_chat(
                prompt,
                chat_id=f"matt-validate-{key}",
                mode=mode,
                profile="fast",
                file_path=attach,
                timeout=420.0,
            )
            media_sizes = {}
            for name in reply.media:
                if bridge.results_dir and (bridge.results_dir / name).is_file():
                    sz = (bridge.results_dir / name).stat().st_size
                    media_sizes[name] = sz
                    if name.endswith(".png") and key == "imagen":
                        last_png = bridge.results_dir / name
            results.append({
                "case": key,
                "ok": bool(reply.media or reply.answer),
                "elapsed_s": round(time.monotonic() - t0, 1),
                "model": reply.model,
                "media": media_sizes,
            })
        except LocalBridgeError as error:
            results.append({"case": key, "ok": False, "elapsed_s": round(time.monotonic() - t0, 1), "error": str(error)})
        print("CASE:", json.dumps(results[-1], ensure_ascii=False))

    if args.release_after:
        print("RELEASE_VRAM:", json.dumps(bridge.release_memory(), ensure_ascii=False))

    if any(not r["ok"] for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Rank an existing shortlist by title similarity with a CPU-only MiniLM model."""
import logging
import math
from threading import Lock


def pick_candidate(scores):
    ranked = sorted(enumerate(scores), key=lambda item: item[1], reverse=True)
    if len(ranked) < 2 or not all(math.isfinite(score) for _, score in ranked):
        return None
    (index, best), (_, second) = ranked[:2]
    return index if best >= 0.33 and best - second >= 0.10 else None


def minilm_selector(directory):
    # Dependencies are optional for the gateway. Only the tokenizer stays loaded.
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    ort.disable_telemetry_events()
    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=96)
    tokenizer.enable_padding()
    weights = directory / "model.onnx"
    if not weights.is_file():
        quantized = directory / "onnx" / "model_quantized.onnx"
        if quantized.is_file():
            weights = quantized
        else:
            raise FileNotFoundError(weights)
    session_options = ort.SessionOptions()
    session_options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    session_options.intra_op_num_threads = 2
    session_options.inter_op_num_threads = 1
    active = Lock()

    def suggest(text, rows):
        if not active.acquire(blocking=False):
            return None
        try:
            batch = tokenizer.encode_batch([text[:500], *(row["title"][:160] for row in rows)])
            tokens = {
                "input_ids": np.asarray([item.ids for item in batch], dtype=np.int64),
                "attention_mask": np.asarray([item.attention_mask for item in batch], dtype=np.int64),
                "token_type_ids": np.asarray([item.type_ids for item in batch], dtype=np.int64),
            }
            model = ort.InferenceSession(str(weights), sess_options=session_options,
                                         providers=["CPUExecutionProvider"])
            hidden, = model.run(None, tokens)
            mask = tokens["attention_mask"][:, :, None]
            pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1)
            unit = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
            return pick_candidate(unit[1:] @ unit[0])
        except Exception as error:
            logging.warning("M.A.T.T. MiniLM suggestion unavailable (%s)", type(error).__name__)
            return None
        finally:
            active.release()

    return suggest

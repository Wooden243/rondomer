from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from threading import Lock
import unicodedata

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


MODEL = Path(__file__).parent / "instance/search_model"
_vectors = OrderedDict()
_lock = Lock()


@lru_cache(maxsize=1)
def encoder():
    tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    model = ort.InferenceSession(str(MODEL / "model_quantized.onnx"), options,
                                 providers=["CPUExecutionProvider"])
    return tokenizer, model


def vectors(texts):
    with _lock:
        tokenizer, model = encoder()
        unique = list(dict.fromkeys(texts))
        result = {text: _vectors[text] for text in unique if text in _vectors}
        missing = [text for text in unique if text not in result]
        for start in range(0, len(missing), 16):
            batch = missing[start:start + 16]
            tokens = tokenizer.encode_batch(batch)
            ids = np.asarray([t.ids for t in tokens], dtype=np.int64)
            mask = np.asarray([t.attention_mask for t in tokens], dtype=np.int64)
            inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
            hidden = model.run(None, {i.name: inputs[i.name] for i in model.get_inputs()})[0]
            pooled = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
            normalized = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9)
            result.update(zip(batch, normalized.astype(np.float32)))
        _vectors.update(result)
        while len(_vectors) > 8192:
            _vectors.popitem(last=False)
        return result


def fold(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def suggest(query, words, examples):
    entries = []
    for row in words:
        entries.append(("words", row, [row["word"], row["meaning"], row["memo"]], row["forms"].splitlines()))
    for row in examples:
        entries.append(("examples", row, [row["sentence"], row["translation"]], []))
    texts = [text for _, _, fields, _ in entries for text in fields if text]
    encoded = vectors([query, *texts])
    needle = fold(query)
    ranked = {"words": [], "examples": []}
    for kind, row, fields, variants in entries:
        normalized = [fold(text) for text in fields + variants if text]
        exact = needle in normalized
        contains = any(needle in text for text in normalized)
        similarity = max(float(encoded[query] @ encoded[text]) for text in fields if text)
        if contains or similarity >= 0.36:
            ranked[kind].append(((exact, contains, similarity), row))
    return {kind: [dict(row) for _, row in sorted(items, key=lambda pair: pair[0], reverse=True)[:5]]
            for kind, items in ranked.items()}

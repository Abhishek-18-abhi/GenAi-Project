"""Local BGE adapters. Pool multiple windows for long passages."""

import itertools
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Protocol

import numpy as np

from ..core.config import settings

inference_lock = Lock()


class Embeddings(Protocol):
    def encode(self, texts: list[str]) -> np.ndarray: ...


class OnnxBGE:
    def __init__(self) -> None:
        import onnxruntime as ort
        from huggingface_hub import snapshot_download
        from tokenizers import Tokenizer

        options = {
            "repo_id": settings.embedding_model,
            "allow_patterns": ["onnx/model.onnx", "tokenizer.json"],
        }
        filename = "onnx/model.onnx"
        if os.getenv("VERCEL"):
            filename = "onnx/model_quantized.onnx"
            options.update(
                repo_id="Xenova/bge-small-en-v1.5",
                revision="ea104dacec62c0de699686887e3f920caeb4f3e3",
                allow_patterns=[filename, "tokenizer.json"],
            )
        if os.getenv("VERCEL"):
            from .weights import weights

            path = weights(options["repo_id"], options["revision"], filename)
        else:
            try:
                path = Path(snapshot_download(**options, local_files_only=True))
            except OSError:
                path = Path(snapshot_download(**options))
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        config = ort.SessionOptions()
        config.intra_op_num_threads = 3
        self.session = ort.InferenceSession(
            str(path / filename), config, providers=["CPUExecutionProvider"]
        )

    def encode(self, texts: list[str]) -> np.ndarray:
        output = []
        for i in range(0, len(texts), 12):
            batch = self.tokenizer.encode_batch(texts[i : i + 12])
            data = {
                k: np.array([getattr(item, attr) for item in batch], dtype=np.int64)
                for k, attr in [
                    ("input_ids", "ids"),
                    ("attention_mask", "attention_mask"),
                    ("token_type_ids", "type_ids"),
                ]
            }
            output.append(
                self.session.run(
                    None, {x.name: data[x.name] for x in self.session.get_inputs()}
                )[0][:, 0].copy()
            )
        return np.concatenate(output)


@lru_cache
def provider() -> Embeddings:
    if settings.embedding_backend == "onnx":
        return OnnxBGE()
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(settings.embedding_model, device="cpu")


def embed(texts: list[str], query: bool = False) -> list[list[float]]:
    """Use the BGE query prefix only at search time."""
    windows = []
    ends = [0]
    for text in texts:
        if query:
            text = "Represent this sentence for searching relevant passages: " + text
        windows.extend(text[i : i + 1400] for i in range(0, len(text), 1400))
        ends.append(len(windows))
    # Avoid concurrent cold loads and ONNX activation spikes.
    with inference_lock:
        raw = provider().encode(windows)
    result = []
    for a, b in itertools.pairwise(ends):
        v = raw[a:b].mean(axis=0)
        result.append((v / np.linalg.norm(v)).tolist())
    return result

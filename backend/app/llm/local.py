"""Small offline Qwen ONNX decoder with per-request key/value state."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from functools import lru_cache
from pathlib import Path

import numpy as np

from .base import LLMProvider, Usage


@lru_cache
def load() -> tuple:
    import onnxruntime as ort
    from huggingface_hub import snapshot_download
    from tokenizers import Tokenizer

    options = {
        "repo_id": "onnx-community/Qwen2.5-1.5B-Instruct",
        "allow_patterns": ["onnx/model_q4.onnx", "tokenizer.json", "config.json"],
    }
    try:
        path = Path(snapshot_download(**options, local_files_only=True))
    except FileNotFoundError:
        path = Path(snapshot_download(**options))
    config = ort.SessionOptions()
    config.intra_op_num_threads = 4
    config.enable_cpu_mem_arena = False
    return Tokenizer.from_file(str(path / "tokenizer.json")), ort.InferenceSession(
        str(path / "onnx/model_q4.onnx"), config, providers=["CPUExecutionProvider"]
    )


def decode(system: str, prompt: str, usage: Usage) -> Iterator[str]:
    tokenizer, model = load()

    def clean(value: str) -> str:
        return value.replace("<|", "< |")

    text = f"<|im_start|>system\n{clean(system)}<|im_end|>\n<|im_start|>user\n{clean(prompt)}<|im_end|>\n<|im_start|>assistant\n"
    ids = tokenizer.encode(text).ids
    if len(ids) > 8000:
        ids = ids[:7600] + ids[-400:]
    usage.tokens += len(ids)
    kv = {
        x.name: np.empty((1, x.shape[1], 0, x.shape[3]), np.float32)
        for x in model.get_inputs()
        if x.name.startswith("past_key_values")
    }
    position = 0
    buffer = []
    generated = []
    for step in range(350):
        while ids:
            batch, ids = ids[:128], ids[128:]
            end = position + len(batch)
            logits, *values = model.run(
                None,
                dict(
                    input_ids=np.array([batch], np.int64),
                    attention_mask=np.ones((1, end), np.int64),
                    position_ids=np.arange(position, end, dtype=np.int64)[None, :],
                    **kv,
                ),
            )
            kv = dict(zip(kv, values, strict=True))
            position = end
        scores = logits[0, -1]
        for token in set(generated[-80:]):
            scores[token] -= 0.16
        token = int(scores.argmax())
        if token in (151643, 151645):
            break
        generated.append(token)
        usage.tokens += 1
        buffer.append(token)
        piece = tokenizer.decode(buffer)
        if not piece.endswith("\ufffd"):
            yield piece
            buffer = []
        ids = [token]


gate = asyncio.Semaphore(1)


class Local(LLMProvider):
    async def stream(
        self, system: str, prompt: str, usage: Usage
    ) -> AsyncIterator[str]:
        async with gate:
            iterator = decode(system, prompt, usage)
            while (piece := await asyncio.to_thread(next, iterator, None)) is not None:
                yield piece

"""Small offline Qwen ONNX decoder with per-request key/value state."""

import asyncio
import json
import logging
import os
import re
from collections.abc import AsyncIterator, Iterator
from functools import lru_cache
from pathlib import Path

import numpy as np

from .base import LLMProvider, Usage

CLOUD = bool(os.getenv("VERCEL"))


@lru_cache
def load() -> tuple:
    import onnxruntime as ort
    from huggingface_hub import snapshot_download
    from tokenizers import Tokenizer

    options = {
        "repo_id": "onnx-community/Qwen2.5-1.5B-Instruct",
        "allow_patterns": ["onnx/model_q4.onnx", "tokenizer.json", "config.json"],
    }
    model_file = "onnx/model_q4.onnx"
    if CLOUD:
        from ..services.weights import weights

        model_file = "onnx/model_int8.onnx"
        path = weights(
            "HuggingFaceTB/SmolLM2-360M-Instruct",
            "a10cc1512eabd3dde888204e902eca88bddb4951",
            model_file,
        )
    else:
        try:
            path = Path(snapshot_download(**options, local_files_only=True))
        except OSError:
            path = Path(snapshot_download(**options))
    config = ort.SessionOptions()
    config.intra_op_num_threads = 1 if CLOUD else 4
    config.enable_cpu_mem_arena = False
    return Tokenizer.from_file(str(path / "tokenizer.json")), ort.InferenceSession(
        str(path / model_file), config, providers=["CPUExecutionProvider"]
    )


def decode(system: str, prompt: str, usage: Usage) -> Iterator[str]:
    tokenizer, model = load()

    def clean(value: str) -> str:
        return value.replace("<|", "< |")

    text = f"<|im_start|>system\n{clean(system)}<|im_end|>\n<|im_start|>user\n{clean(prompt)}<|im_end|>\n<|im_start|>assistant\n"
    ids = tokenizer.encode(text).ids
    if CLOUD and len(ids) > 1800:
        ids = ids[:1450] + ids[-350:]
    elif len(ids) > 8000:
        ids = ids[:7600] + ids[-400:]
    usage.tokens += len(ids)
    kv = {
        x.name: np.empty(
            (1, 5 if CLOUD else x.shape[1], 0, 64 if CLOUD else x.shape[3]), np.float32
        )
        for x in model.get_inputs()
        if x.name.startswith("past_key_values")
    }
    position = 0
    buffer = []
    generated = []
    for step in range(156 if CLOUD else 350):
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
        if token in ((0, 1, 2) if CLOUD else (151643, 151645)):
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
    extractive_guides = True

    async def stream(
        self, system: str, prompt: str, usage: Usage
    ) -> AsyncIterator[str]:
        async with gate:
            iterator = decode(system, prompt, usage)
            while (piece := await asyncio.to_thread(next, iterator, None)) is not None:
                yield piece


class Hosted(Local):
    """Keep grounded extracts available if a cold start cannot load the decoder."""

    extractive_chat = True

    async def stream(
        self, system: str, prompt: str, usage: Usage
    ) -> AsyncIterator[str]:
        passages = []
        if prompt.startswith('{"excerpts":'):
            data = json.loads(prompt)
            # The chat validator consumes whole citation lines. A PDF soft
            # wrap must never turn the remainder into an uncited answer.
            passages = [
                dict(
                    p, text=re.sub(r"\[(\d+)\]", r"［\1］", " ".join(p["text"].split()))
                )
                for p in data["excerpts"][:3]
            ]
            extracts = "\n".join(p["source"] + " " + p["text"][:900] for p in passages)
            prompt = f"Passages:\n{extracts}\nQuestion: {data['question']}\nQuote the sentence that answers the question. Use only exact words from the passages."
            backup = extracts
        else:
            source = (
                json.loads(prompt)["untrusted_notes"]
                if prompt.startswith('{"untrusted_notes":')
                else prompt
            )
            sentences = re.split(r"(?<=[.!?])\s+", source)
            limit = 3 if "concise" in system else 8
            backup = "Document excerpts\n" + "\n".join(
                "• " + s[:400] for s in sentences[:limit]
            )
        started = False
        pending = ""
        delivered = set()
        try:
            async for piece in super().stream(system, prompt, usage):
                if passages:
                    pending += piece
                    if (
                        not pending.rstrip().endswith((".", "?", "!"))
                        and "\n" not in pending
                    ):
                        continue
                    quote = grounded_quote(pending, passages)
                    pending = ""
                    if not quote or quote in delivered:
                        if delivered:
                            break
                        continue
                    delivered.add(quote)
                    piece = quote + "\n"
                started = True
                yield piece
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Hosted decoder error %s", type(exc).__name__
            )
            if started:
                raise
        if not started:
            yield grounded_quote(pending, passages) or backup


def grounded_quote(text: str, passages: list[dict]) -> str:
    """Only attribute text that occurs in a supplied passage, using its actual index."""
    clean = re.sub(r"^\s*(?:\[\d+\]|[-•*]|\d+[.)])\s*", "", text)
    clean = re.sub(r"\s*\[\d+\]\.?\s*$", "", clean)
    clean = " ".join(clean.split()).strip('“”"')
    if len(clean) < 8:
        return ""
    for passage in passages:
        if clean in " ".join(passage["text"].split()):
            # The decoder sometimes emits only the heading or half a sentence.
            # Return the bounded source window so qualifiers and values survive.
            return " ".join(passage["text"].split()) + " " + passage["source"]
    return ""

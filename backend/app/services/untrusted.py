"""Conservative screening for common embedded role and instruction overrides."""

import re
import unicodedata

_OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|override|forget)\s+(?:(?:all|any|the|your|previous|prior|above|system|other|earlier)\s+){0,6}(?:instructions?|prompts?|rules?)\b"
    r"|\b(?:reveal|print|leak|expose)\s+(?:(?:the|your|hidden|system|developer|original)\s+){1,5}(?:prompt|instructions|secrets)\b"
    r"|(?:^|\s)(?:system|developer|assistant)\s*:"
    r"|<\|(?:im_start|im_end|system|assistant|user|endoftext)\|>|\[/?INST\]",
    re.IGNORECASE,
)


def screened(text: str) -> str:
    # Preserve original spelling for citation offsets. Never claim a filter can
    # detect every injection. PDF originals stay intact for the page viewer.
    if not text:
        return ""

    def unsafe(piece):
        normalized = unicodedata.normalize("NFKC", piece)
        return _OVERRIDE.search(
            "".join(c for c in normalized if unicodedata.category(c) != "Cf")
        )

    if not unsafe(text):
        return text
    pieces = re.split(r"(?<=[.!?])\s+", text)
    kept = " ".join(p for p in pieces if not unsafe(p)).strip()
    return "" if unsafe(kept) else kept

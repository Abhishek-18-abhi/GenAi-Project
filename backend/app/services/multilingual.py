"""Multilingual language detection and localized response helpers (EN / HI / MR)."""

from __future__ import annotations

import re

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

# High-signal Marathi function words and unique characters (\u0933 = ळ).
_MARATHI_HINTS = {
    "आहे",
    "आहेत",
    "नाही",
    "कसे",
    "काय",
    "मध्ये",
    "साठी",
    "किंवा",
    "म्हणजे",
    "करते",
    "असते",
    "माहिती",
    "तुम्ही",
    "या",
    "ह्या",
    "आणि",
}

_HINDI_HINTS = {
    "है",
    "हैं",
    "नहीं",
    "कैसे",
    "क्या",
    "में",
    "लिए",
    "और",
    "करता",
    "होता",
    "जानकारी",
    "आप",
    "यह",
    "इस",
    "को",
    "की",
    "से",
}

_ROMANIZED_MR_RE = re.compile(r"\b(?:marathi|ahe|aahe|madhe|sathi|kase|kay)\b", re.I)
_ROMANIZED_HI_RE = re.compile(r"\b(?:hindi|hai|kya|kaise|samjhao|batao)\b", re.I)

SUPPORTED_LANGUAGES = ("en", "hi", "mr")


def normalize_language(language: str | None) -> str:
    """Normalize explicit language codes (`auto`, `en`, `hi`, `mr`, or full names)."""
    raw = (language or "auto").strip().lower()
    if raw in {"en", "english"}:
        return "en"
    if raw in {"hi", "hindi", "हिन्दी", "हिंदी"}:
        return "hi"
    if raw in {"mr", "marathi", "मराठी"}:
        return "mr"
    return "auto"


def detect_language(text: str, explicit: str | None = "auto") -> str:
    """Detect English (`en`), Hindi (`hi`), or Marathi (`mr`), honoring explicit override."""
    norm = normalize_language(explicit)
    if norm in SUPPORTED_LANGUAGES:
        return norm

    cleaned = (text or "").strip()
    if not cleaned:
        return "en"

    if _DEVANAGARI_RE.search(cleaned):
        tokens = set(re.findall(r"[\u0900-\u097F]+", cleaned))
        mr_score = len(tokens & _MARATHI_HINTS) + (2 if "\u0933" in cleaned else 0)
        hi_score = len(tokens & _HINDI_HINTS)
        if mr_score > hi_score:
            return "mr"
        return "hi"

    if _ROMANIZED_MR_RE.search(cleaned):
        return "mr"
    if _ROMANIZED_HI_RE.search(cleaned):
        return "hi"
    return "en"


def language_prompt_instruction(lang: str) -> str:
    """Return strict LLM output-language instruction preserving `[Page X]` citations."""
    if lang == "hi":
        return (
            "Respond entirely in clear natural Hindi (हिन्दी, Devanagari script). "
            "Keep technical terms recognizable where helpful and always keep citations formatted literally as [Page X]."
        )
    if lang == "mr":
        return (
            "Respond entirely in clear natural Marathi (मराठी, Devanagari script). "
            "Keep technical terms recognizable where helpful and always keep citations formatted literally as [Page X]."
        )
    return "Respond in clear English with literal [Page X] citations."


def localized_no_evidence_message(lang: str) -> str:
    """Return refusal message when retrieval is below minimum relevance threshold."""
    if lang == "hi":
        return "यह जानकारी अपलोड किए गए दस्तावेज़(ओं) में नहीं मिली। कृपया दस्तावेज़ से जुड़ा विशिष्ट प्रश्न पूछें।"
    if lang == "mr":
        return "ही माहिती अपलोड केलेल्या दस्तऐवजांमध्ये आढळली नाही. कृपया दस्तऐवजाशी संबंधित नेमका प्रश्न विचारा."
    return "I could not find this in the uploaded document(s)."


def localized_fallback_header(lang: str, kind: str) -> str:
    """Localized heading when offline extractive fallback answers in Hindi or Marathi."""
    if lang == "hi":
        return {
            "summary": "दस्तावेज़ सारांश (ऑफ़लाइन एक्सट्रैक्टिव मोड)",
            "qa": "दस्तावेज़ से प्राप्त प्रमुख संदर्भ:",
            "compare": "दोनों दस्तावेज़ों की तुलना (ऑफ़लाइन विश्लेषण)",
        }.get(kind, "दस्तावेज़ विश्लेषण")
    if lang == "mr":
        return {
            "summary": "दस्तऐवज सारांश (ऑफलाइन एक्सट्रॅक्टिव्ह मोड)",
            "qa": "दस्तऐवजातील संबंधित संदर्भ:",
            "compare": "दोन दस्तऐवजांची तुलना (ऑफलाइन विश्लेषण)",
        }.get(kind, "दस्तऐवज विश्लेषण")
    return {
        "summary": "Document Summary",
        "qa": "Most relevant passages found in your document:",
        "compare": "Document Comparison",
    }.get(kind, "Document Analysis")

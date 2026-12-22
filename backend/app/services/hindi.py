"""Resolve Hindi location questions against names in owner-filtered English passages."""

import re
import unicodedata

from .untrusted import screened

# Translate category words separately from proper names. Never ask a generator
# to guess a spelling and then retrieve evidence for the guessed entity.
_CATEGORIES = {
    "अनुसंधान": "research",
    "शोध": "research",
    "केंद्र": "centre",
    "केन्द्र": "centre",
    "संस्थान": "institute",
    "कार्यालय": "office",
    "मुख्यालय": "headquarters",
    "संग्रहालय": "museum",
    "विश्वविद्यालय": "university",
    "विद्यालय": "school",
    "पुस्तकालय": "library",
    "अस्पताल": "hospital",
    "प्रयोगशाला": "laboratory",
    "पार्क": "park",
    "स्टेशन": "station",
    "कंपनी": "company",
    "शाखा": "branch",
    "होटल": "hotel",
    "मंदिर": "temple",
    "कारखाना": "factory",
    "बैंक": "bank",
}
_SKIP = set("कहाँ कहां है हैं स्थित पर में का की के".split())
_CONSONANTS = dict(
    zip(
        "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
        "kkggnccjjnttddnttddnppbbmyrlvsssh",
        strict=True,
    )
)


def signature(word: str) -> str:
    if word.isascii():
        value = (
            re.sub("ch", "k", word.lower().replace("ai", "ay"))
            .replace("sh", "s")
            .replace("ph", "f")
            .replace("w", "v")
        )
        value = re.sub("[aeiouh]", "", value)
    else:
        value = "".join(
            _CONSONANTS.get(c, "") for c in unicodedata.normalize("NFD", word)
        )
    return re.sub(r"(.)\1+", r"\1", value)


def location_terms(question):
    words = re.findall(r"[\u0900-\u097f]+|[A-Za-z0-9_-]+", question.replace("।", " "))
    if not {"कहाँ", "कहां"}.intersection(words):
        return None
    return [_CATEGORIES.get(w, w) for w in words if w not in _SKIP]


def resolve(terms, candidates):
    """Only use complete, unambiguous name matches within a single candidate."""
    matches = {}
    for row in candidates:
        words = re.findall(r"[a-zA-Z0-9_-]+", screened(row["content"]))
        normalized = {w.casefold().replace("center", "centre") for w in words}
        resolved = []
        for term in terms:
            if term.isascii():
                if term.lower() not in normalized:
                    break
                resolved.append(term)
                continue
            code = signature(term)
            names = {
                w.casefold() for w in words if w.istitle() and signature(w) == code
            }
            if len(code) < 2 or len(names) != 1:
                break
            resolved.append(names.pop())
        else:
            matches.setdefault(" ".join(resolved), []).append(row)
    if len(matches) == 1:
        return next(iter(matches.items()))
    return "", []


def cited_location(terms, evidence, translation):
    """Return only a location explicitly attached to the requested subject.

    Keep the original proper names. A model may suggest a Devanagari
    rendering of the first name, but it cannot supply a new location.
    """
    pattern = (
        r"\b(?:is|was|are|were)\s+(?:located\s+|based\s+|situated\s+)?(?:in|at|near)\s+"
    )
    for item in evidence:
        for sentence in re.split(r"(?<=[.!?])\s+", item["text"]):
            parts = re.split(
                pattern, " ".join(sentence.split()), maxsplit=1, flags=re.I
            )
            if len(parts) != 2 or not resolve(terms, [{"content": parts[0]}])[0]:
                continue
            if re.search(
                r"\b(?:not|never|if|unless|whether|formerly|no longer)\b",
                parts[0],
                re.I,
            ):
                continue
            place = parts[1].rstrip(".")
            if not re.fullmatch(
                r"[A-Z][a-zA-Z-]+(?:(?:,? )[A-Z][a-zA-Z-]+){0,5}", place
            ):
                continue
            code = signature(place.split(",")[0].split()[0])
            variants = {
                word
                for word in re.findall(r"[\u0900-\u0963]+", translation)
                if len(code) >= 3 and signature(word) == code
            }
            label = (
                next(iter(variants)) + " (" + place + ")"
                if len(variants) == 1
                else place
            )
            return f"स्थान — {label} {item['source']}"
    return None

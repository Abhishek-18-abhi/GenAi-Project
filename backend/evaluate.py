"""Offline retrieval sanity check on an in-memory, three-page sample PDF."""

import numpy as np
import pymupdf
from app.services.chunker import chunks
from app.services.embeddings import embed
from app.services.pdf_parser import parse

SAMPLE = [
    (
        "Solar panels convert sunlight into electricity.",
        "What turns sunlight into electrical power?",
    ),
    ("Penguins live in Antarctica and eat fish.", "What food do penguins eat?"),
    (
        "The Jaipur library opens at nine in the morning.",
        "When does the Jaipur library open?",
    ),
]


def main() -> None:
    """Measure top-one page hits independently of the language model."""
    with pymupdf.open() as pdf:
        for text, _ in SAMPLE:
            pdf.new_page().insert_text((72, 72), text)
        parts = chunks(parse(pdf.tobytes()))
    matrix = np.array(embed([text for _, text in parts]))
    queries = np.array(embed([question for _, question in SAMPLE], True))
    hits = 0
    for page, scores in enumerate(queries @ matrix.T, 1):
        found = parts[scores.argmax()][0]
        print(f"Expected page {page}, retrieved {found}, cosine {scores.max():.3f}")
        hits += found == page
    print(f"Retrieval hit-rate@1 {hits}/{len(SAMPLE)} ({hits / len(SAMPLE):.0%})")


if __name__ == "__main__":
    main()

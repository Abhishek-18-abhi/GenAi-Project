"""Regression tests for hybrid ranking, page extraction and citation rendering."""

from uuid import uuid4

import pymupdf
import pytest
from app.services import ranking
from app.services.pdf_parser import parse, parse_range
from app.services.rag_pipeline import MISSING, sources


def table():
    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_text((50, 40), "Approved budget in dollars")
        for x in (50, 210, 370):
            p.draw_line((x, 70), (x, 190))
        for y in (70, 110, 150, 190):
            p.draw_line((50, y), (370, y))
        for i, row in enumerate(
            [("Site", "Revenue"), ("Jaipur", "4200"), ("Goa", "7800")]
        ):
            for j, text in enumerate(row):
                p.insert_text((60 + 160 * j, 94 + 40 * i), text)
        return doc.tobytes()


def scan():
    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_text((50, 140), "Orchid number 4900", fontsize=27)
        image = p.get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes()
        doc.delete_page(0)
        doc.new_page().insert_text((50, 80), "Quarterly overview")
        p = doc.new_page()
        p.insert_image(p.rect, stream=image)
        # Keep identical scan pixels while limiting remote database transfer time.
        return doc.tobytes(deflate=True)


def test_table():
    data = table()
    value = parse(data)[0]
    assert "Approved budget" in value
    assert "Site | Revenue :: Jaipur | 4200" in value
    assert "Site | Revenue :: Goa | 7800" in value
    assert value.count("7800") == 1
    pos, snippet = ranking.focus(value, {"revenue": 1, "goa": 1})
    assert snippet == "Site | Revenue :: Goa | 7800" and value[pos:].startswith(snippet)
    image, marked = parse_range(data, 1, 0, dict(excerpt=snippet, pdf=False))
    assert image.startswith(b"\xff\xd8") and marked


def test_scan_and_flatten():
    data = scan()
    text = parse(data)
    assert len(text) == 2 and "4900" in text[1] and "Orchid" in text[1]
    output, marked = parse_range(data, 2, 0, dict(excerpt=text[1], pdf=True))
    assert marked
    with pymupdf.open(stream=output, filetype="pdf") as doc:
        assert len(doc) == 1 and doc[0].get_images() and not doc[0].get_links()
    with pytest.raises(ValueError):
        parse_range(data, 3, 0, dict(excerpt="", pdf=False))


def test_fusion_and_threshold(monkeypatch):
    a, b, c = [
        {"id": i, "document_id": uuid4(), "page": 1, "content": t, "score": s}
        for i, t, s in [
            (1, "Orchid report 2022", 0.92),
            (2, "Orchid report 2023", 0.8),
            (3, "Company history", 0.32),
        ]
    ]
    rows = ranking.fuse([a, b], [c, b])
    assert rows[0]["id"] == 2 and len(rows) == 3
    assert rows[0]["rrf"] == pytest.approx(2 / 62)
    monkeypatch.setattr(ranking, "embed", lambda texts: [[0.8] for _ in texts])
    hits = ranking.rerank("Orchid 2023", [1], rows, 0.48, 0.53)
    assert [row["id"] for row in hits] == [2]
    assert not ranking.rerank("Orchid 2025", [1], rows, 0.48, 0.53)
    monkeypatch.setattr(ranking, "embed", lambda texts: [[0.2] for _ in texts])
    assert not ranking.rerank("ocean tides", [1], rows, 0.48, 0.53)
    assert ranking.lexical_query("Where is RX-150?") == '"rx" OR "150"'


def test_no_manufactured_sources():
    row = dict(
        id=uuid4(),
        document_id=uuid4(),
        filename="test",
        page=2,
        content="Prose",
        excerpt="rose",
        offset=1,
    )
    assert not sources([row], "No citation")
    assert not sources([row], "Claim [7]")
    assert not sources([row], MISSING)
    ref = sources([row], "rose [1]")[0]
    assert ref["snippet"] == "rose" and ref["document_id"] == str(row["document_id"])


def test_weak_shared_subject_and_identifiers(monkeypatch):
    def rank(text, query, similarity):
        row = dict(
            id=uuid4(), document_id=uuid4(), page=1, content=text, score=similarity
        )
        monkeypatch.setattr(
            ranking, "embed", lambda values: [[similarity] for _ in values]
        )
        return ranking.rerank(query, [1], ranking.fuse([row], [row]), 0.48, 0.53)

    assert not rank(
        "The Jaipur library opens at nine.", "Who owns the Jaipur library?", 0.59
    )
    assert not rank(
        "Reference XY-9184 is assigned to finance.", "Who handles ZX-9184?", 0.86
    )
    assert rank(
        "Reference ZX-9184 is assigned to finance.", "Who handles ZX-9184?", 0.69
    )


def test_focus_sentence():
    text = "Operations desk. The dispatch code is ORCHID-726. Return the folder."
    offset, snippet = ranking.focus(text, {"dispatch": 1, "code": 1})
    assert snippet == "The dispatch code is ORCHID-726."
    assert text[offset : offset + len(snippet)] == snippet

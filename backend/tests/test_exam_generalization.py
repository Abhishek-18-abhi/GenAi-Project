import pymupdf
import pytest
from app.services.chunker import chunks
from app.services.pdf_child import extract
from app.services.rag_pipeline import exam_field


def pdf_rows(*pages):
    with pymupdf.open() as doc:
        for text in pages:
            doc.new_page().insert_text((36, 60), text)
        data = doc.tobytes()
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        extracted = extract(doc, 1, len(doc), data)
    return [dict(page=page, content=text) for page, text in chunks(extracted)]


@pytest.mark.parametrize(
    "title,code,marks",
    [
        ("Accounting", "Course code - AC-541", "Maximum Marks = 75"),
        ("History", "COURSE CODE: 34B", "Total marks: 40"),
        ("Astronomy", "Course Code: AST/02", "Max. Marks: 12.5"),
        ("Statistics", "Course code: STA 202", "Total marks: 100"),
        ("Geography", "Course Code: GEO_23", "Max Marks: 25"),
        ("Mathematics", "Course code: MA", "Max marks: 20"),
    ],
)
def test_complete_exam_fields_from_pdf(title, code, marks):
    rows = pdf_rows(f"{title}\n{code}\n{marks}")
    for question, expected in [
        (f"Course code for {title}?", code),
        ("What are the total marks for this exam?", marks),
    ]:
        [answer] = exam_field(question, rows)
        assert answer["page"] == 1
        assert answer["excerpt"] == expected
        assert answer["content"].startswith(expected, answer["offset"])


@pytest.mark.parametrize(
    "text",
    [
        "Course Code: pending\nTotal marks: 100/200",
        "Course Code: TBA\nTotal marks: 45 / 50",
        "Course code: D-401\nCourse code: B-401\nMax marks: 80\nTotal marks: 90",
        "Course code: ABC/\nMinimum marks: 40",
        "Course Code:\nInstructions\nTotal marks:\n1. Answer all questions.",
    ],
)
def test_ambiguous_or_incomplete_fields_fall_back(text):
    rows = pdf_rows(text)
    assert not exam_field("Course code?", rows)
    assert not exam_field("Maximum marks?", rows)


def test_subject_and_page_scope():
    rows = pdf_rows("Art History\nCourse code: AH306", "Total marks: 30")
    assert not exam_field("Course code for History?", rows)
    assert not exam_field("Total marks?", rows)
    assert exam_field("Course code for Art History?", rows)


def test_inline_header_keeps_only_the_requested_field():
    rows = pdf_rows("Course Name: Ethics   Course Code: ETH310   Max Marks: 65")
    assert exam_field("Course code for Ethics?", rows)[0]["excerpt"] == "Course Code: ETH310"
    assert exam_field("Total marks?", rows)[0]["excerpt"] == "Max Marks: 65"

from app.services.ranking import focus, rerank


def test_range_needs_one_complete_matching_row_and_column():
    header = "At least | Less than | Single | Joint :: "
    line = header + "1,200 | 1,250 | 121 | 99"
    rows = [{"content": header + "1,150 | 1,200 | 118 | 96\n" + line}]

    def lookup(field, end):
        return rerank(
            f"What {field} amount appears for at least 1200 but less than {end}?",
            [],
            rows,
            0.48,
            0.53,
        )

    assert lookup("single", "1,250")[0]["excerpt"] == line
    assert not lookup("senior", "1,250")
    assert not lookup("joint", "1,300")


def test_focus_never_joins_two_columns():
    text = (
        "The ensemble achieved excellent results.\n\f\nA different test error is shown."
    )
    assert focus(text, {"ensemble": 3, "error": 1})[1] == text.splitlines()[0]


def test_depth_field_requires_a_measurement(monkeypatch):
    from app.services import ranking

    monkeypatch.setattr(ranking, "embed", lambda texts: [[0.83] for _ in texts])
    source = "The network is deep. The network has a depth of 42 layers."
    rows = [
        dict(page=1, content=source, score=0.8, rrf=0.03, document_id=1),
        dict(
            page=2, content="The network is deep.", score=0.9, rrf=0.03, document_id=1
        ),
    ]
    ranked = rerank("How deep is the network?", [1], rows, 0.48, 0.53)
    assert len(ranked) == 1 and "42 layers" in ranked[0]["excerpt"]


def test_blank_space_is_not_a_column_boundary():
    text = "Water sampling\n\n\nThe team measured salinity at 14 parts per thousand."
    assert focus(text, {"sampling": 1, "salinity": 1})[1] == text


def test_layout_offsets_and_scoped_caption():
    from app.services.ranking import layout_passage

    text = "Title\nA. Author Westfield University\n\f\nFigure 3. Pressure distribution.\nThe spacecraft landed in the ocean."
    row = dict(content=text, page=1)
    for q, expected in [
        ("What does Figure 3 show?", "Pressure distribution"),
        ("Which institution is listed under the authors?", "Westfield University"),
        ("Where did the spacecraft land?", "ocean"),
    ]:
        found = layout_passage(q, row)
        assert expected in found["excerpt"]
        assert text.startswith(found["excerpt"], found["offset"])
    assert not layout_passage("What does Figure 30 show?", row)
    assert not layout_passage("Where did the helicopter land?", row)


def test_exam_fields_use_exact_citations_and_require_unique_evidence():
    from app.services.rag_pipeline import exam_field

    content = "Course Name: Applied Physics\nCourse Code: PHY103\nMax Marks: 60"
    row = dict(page=1, content=content)
    for q, value in [
        ("What is the maximum marks for this examination?", "Max Marks: 60"),
        ("What is the course code for Applied Physics?", "Course Code: PHY103"),
    ]:
        answer = exam_field(q, [row])[0]
        assert answer["excerpt"] == value
        assert content.startswith(value, answer["offset"])
        assert not exam_field(q, [row, row])
    assert not exam_field("What is the course code for Botany?", [row])
    assert not exam_field("What are the minimum marks?", [row])

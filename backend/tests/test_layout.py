from app.services.ranking import rerank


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

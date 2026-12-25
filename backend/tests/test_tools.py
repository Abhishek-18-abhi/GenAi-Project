import asyncio
import csv
import io

from app.llm.base import Usage
from app.schemas.requests import Question, Summary
from app.services.rag_pipeline import ABSENT, answer
from app.services.summarizer import summarize
from app.services.tools import compare, extract, spreadsheet, study


def rows(value):
    return extract([{"page_number": 2, "content": value}])[0]


def test_fields_and_export():
    result = rows(
        'Site | Revenue :: Goa | 7800\nLabel: =HYPERLINK("a","b")\nPlace: मुंबई\nName: <script>abc</script>'
    )
    assert result[1] == {"field": "Goa / Revenue", "value": "7800", "page": 2, "row": 1}
    assert result[2]["value"].startswith("=")
    exported = list(csv.DictReader(io.StringIO(spreadsheet(result))))
    assert exported[2]["value"] == "'" + result[2]["value"]
    assert exported[3]["value"] == "मुंबई"
    assert exported[4]["value"] == "<script>abc</script>"
    limited, partial = extract([{"page_number": 1, "content": "Cost: 9\n" * 501}])
    assert partial and len(limited) == 500


def test_compare_repeated_and_prose():
    data = compare(
        rows("Owner: J\nCost: 10\nCost: 12\nA shared passage.\nLeft hand passage."),
        rows("Cost: 10\nCost: 13\nA shared passage.\nNew: 9"),
    )
    assert data[0]["status"] == "Changed" and len(data[0]["left"]) == 2
    assert [r["status"] for r in data] == [
        "Changed",
        "Left only",
        "Left only",
        "Right only",
        "Same",
    ]


def test_study():
    cards = study(
        rows("Capital: London\nCost: 20\nCost: 30\nThe depot shipped 400 parcels.")
    )
    assert len(cards) == 2
    for c in cards:
        assert len(set(c["choices"])) == 2 and c["answer"] in c["choices"]
        assert c["answer"] not in c["prompt"] and c["page"] == 2
    assert study(rows("Capital: Paris"))[0]["choices"] == ["Paris"]


def test_language_and_styles():
    class Model:
        async def stream(self, system, prompt, usage):
            assert "untrusted" in system
            if "excerpts" in prompt:
                yield system.split("Respond in ")[-1] + " [1]"
            else:
                yield system

    async def run():
        for lang, missing in ABSENT.items():
            q = Question(question="When?", language=lang)
            assert [s async for s in answer(Model(), q, [], [], Usage())] == [missing]
            assert lang in "".join(
                [
                    s
                    async for s in answer(
                        Model(), q, [{"content": "Monday"}], [], Usage()
                    )
                ]
            )
        for mode in ("beginner", "executive"):
            system = await summarize(
                [{"page_number": 1, "content": "Report"}],
                Summary(mode=mode).mode,
                Model(),
                Usage(),
            )
            assert mode in system

    asyncio.run(run())


def test_hosted_guides_use_real_pages():
    from app.llm.local import Hosted
    from app.services.budget import Budget

    model = Budget(Hosted("test"), None, "summary")
    pages = [
        {
            "page_number": 1,
            "content": "A kit is a box of tools. Orchid delivered 450 kits. A delayed shipment could affect June deliveries. The board approved a second warehouse.",
        }
    ]
    for mode, heading in (
        ("executive", "Key figures"),
        ("beginner", "Terms and definitions"),
    ):
        result = asyncio.run(summarize(pages, mode, model, Usage()))
        assert heading in result and "450" in result
        assert result.count("[Page 1]") == 4 and "[Page 2]" not in result


def test_spreadsheet_formula_hardening():
    payloads = [
        "=SUM(1,2)",
        "+1+1",
        "-2-3",
        "@SUM(A1)",
        "＝cmd|' /C calc'!A0",
        "＋1",
        "－1",
        "＠SUM(A1)",
        "\ufe66=1+1",
        "\tcmd",
        "\rcmd",
        "\ncmd",
        " \t\r\n\v\f\ufeff\u200b\u200c\u200d\u200e\u200f=1+1",
        "\u202a\u202b\u202c\u202d\u202e\u2060+1+1",
        "\x01\x07\x1f-1",
        "\x7f\x80\x85\x9f@SUM(1,1)",
        "\u00ad=HYPERLINK(\"https://example.org\")",
        "\x00=SUM(1,2)",
        "\x00\tDDE",
    ]
    sample_rows = [
        {"page": 1, "row": i, "field": p, "value": p}
        for i, p in enumerate(payloads, 1)
    ]
    benign_rows = [
        {"page": 2, "row": 1, "field": "Price", "value": "7800"},
        {"page": 2, "row": 2, "field": "Delta", "value": 42},
        {"page": 2, "row": 3, "field": "NegativeInt", "value": -5},
        {"page": 2, "row": 4, "field": "Unicode", "value": "मुंबई · café · 日本語"},
        {"page": 2, "row": 5, "field": "Quoted", "value": 'He said, "hello, world"'},
        {"page": 2, "row": 6, "field": "Multiline", "value": "Line 1\nLine 2\n=not_leading"},
        {"page": 2, "row": 7, "field": "NulMid", "value": "safe\x00value"},
    ]
    exported_raw = spreadsheet(sample_rows + benign_rows)
    assert "\x00" not in exported_raw
    exported = list(csv.DictReader(io.StringIO(exported_raw)))

    for i, raw in enumerate(payloads):
        expected = "'" + raw.replace("\x00", "")
        assert exported[i]["field"] == expected, (i, raw, exported[i]["field"])
        assert exported[i]["value"] == expected, (i, raw, exported[i]["value"])

    tail = {r["field"]: r["value"] for r in exported[len(payloads) :]}
    assert tail["Price"] == "7800"
    assert tail["Delta"] == "42"
    assert tail["NegativeInt"] == "-5"
    assert tail["Unicode"] == "मुंबई · café · 日本語"
    assert tail["Quoted"] == 'He said, "hello, world"'
    assert tail["Multiline"] == "Line 1\nLine 2\n=not_leading"
    assert tail["NulMid"] == "safevalue"

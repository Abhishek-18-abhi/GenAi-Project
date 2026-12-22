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

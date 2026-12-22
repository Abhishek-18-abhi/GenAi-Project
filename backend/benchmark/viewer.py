"""Render the saved case traces as a self-contained, searchable comparison."""

import json
from html import escape
from pathlib import Path

from .metrics import aggregate, display, percent, score


def panel(run, name):
    def fmt(doc, n):
        return f"{escape(doc)} · p. {int(n)}"

    pages = " / ".join(fmt(doc, n) for doc, n in run["retrieved"]) or "None"
    refs = "".join(
        f"<li><b>{fmt(r['document'], r['page'])}</b><br>{escape(r['snippet'])}</li>"
        for r in run["citations"]
    )
    warning = ""
    if run.get("score", {}).get("covered") and run["score"].get("visible") is False:
        warning = '<p class="bad">Check answer text — a cited detail is absent.</p>'
    return f"""<section><h3>{name}</h3>{warning}<small>Retrieved in order</small><p>{pages}</p>
    <small>Answer</small><pre>{escape(run["answer"])}</pre>
    <small>Cited passages</small><ul>{refs or "<li>None</li>"}</ul></section>"""


def table_rows(rows):
    totals = {}
    cards = []
    for version in ("before", "after"):
        totals[version] = aggregate([score(r["case"], r[version]) for r in rows])
    for label, before in totals["before"].items():
        after = totals["after"][label]
        if not before[1] or not after[1]:
            delta = "N/A"
        else:
            delta = f"{percent(after) - percent(before):+.1f} pp"
        cards.append(
            f"<tr><th>{label}</th><td>{display(before)}</td><td>{display(after)}</td><td>{delta}</td></tr>"
        )
    return "".join(cards)


def render(rows, revisions=None):
    before_label, after_label = ("Phase A", "Phase B")
    if revisions:
        before_label += " · " + escape(revisions["before"][:7])
        after_label += " · " + escape(revisions["after"][:7])
    documents = len({r["case"]["document"] for r in rows})
    positives = sum(bool(r["case"]["page"]) for r in rows)
    summary = f"{documents} synthetic PDFs · {positives} answerable and {len(rows) - positives} unanswerable questions"
    cards = ['<tbody data-set="">' + table_rows(rows) + "</tbody>"]
    for split in ("Development", "Holdout"):
        subset = [r for r in rows if r["case"].get("split") == split]
        if subset:
            cards.append(
                f'<tbody hidden data-set="{split}">' + table_rows(subset) + "</tbody>"
            )
    cases = []
    for record in rows:
        c = record["case"]
        expected = (
            (
                escape(c["document"])
                + ".pdf · p. "
                + str(c["page"])
                + " · "
                + " / ".join(map(escape, c["evidence"]))
            )
            if c["page"]
            else "No supporting answer"
        )
        status = []
        for version in ("before", "after"):
            s = score(c, record[version])
            status.append(
                s["covered"] and s["correct"] == s["cited"]
                if s["positive"]
                else s["abstained"]
            )
        result = {
            (True, True): "Both passed",
            (True, False): "Regression",
            (False, True): "Improved",
            (False, False): "Both missed",
        }[tuple(status)]
        scope = "Library" if c["library"] else "Document"
        cases.append(f"""<details data-split="{escape(c.get("split", ""))}" data-result="{result}" data-kind="{escape(c["kind"])}"><summary><span class="badge {"ok" if status[1] else "bad"}">{result}</span>
        <span>{escape(c["question"])}</span><small>{escape(c.get("split", ""))} {scope} · {escape(c["kind"])}</small></summary>
        <div class="expected">Expected &nbsp; {expected}</div>
        <div class="compare">{panel(record["before"], before_label)}{panel(record["after"], after_label)}</div></details>""")
    page = (
        PAGE.replace("<!--summary-->", summary)
        .replace("<!--before-->", before_label)
        .replace("<!--after-->", after_label)
    )
    if any("split" in r["case"] for r in rows):
        page = page.replace(
            "<!--split-->",
            '<label class="tools">Evaluation set <select id="split" aria-label="Evaluation set"><option value="">Both sets</option><option>Holdout</option><option>Development</option></select></label>',
        )
    return page.replace("<!--table-->", "".join(cards)).replace(
        "<!--cases-->", "".join(cases)
    )


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'">
<title>DocuMind · Retrieval evaluation</title><style>
*{box-sizing:border-box}body{margin:0;background:#f5f7f3;color:#173932;font:16px/1.5 system-ui}main{max-width:1060px;padding:40px 22px;margin:auto}
header{padding:28px 30px;background:#103f37;color:white;border-radius:16px 16px 0 0}header small{color:#caf5b8;font-weight:700;letter-spacing:.13em}
h1{font:normal clamp(30px,5vw,48px)/1.15 Georgia;margin:10px 0}h2{margin:34px 0 8px}h3{margin:0 0 14px}
.scroll{overflow:auto;background:white;border-radius:0 0 16px 16px}table{border-collapse:collapse;width:100%;min-width:650px}td,th{padding:12px 18px;text-align:right;border-bottom:1px solid #e2e9e6;font-variant-numeric:tabular-nums}th:first-child{text-align:left}td:nth-child(3){font-weight:700;color:#095d4d}
p,small{color:#46675e}p{margin:4px 0 14px}.tools{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:16px 0}
input,select{font:inherit;padding:10px 12px;border:1px solid #bfd3c9;border-radius:9px;color:inherit;background:white;max-width:100%}input{flex:1;min-width:190px}
details{border-radius:11px;background:white;border:1px solid #dce6df;margin-bottom:9px;overflow-wrap:anywhere}summary{display:flex;align-items:center;padding:15px;gap:14px;font-weight:600;cursor:pointer}
summary small{margin-left:auto;font-weight:400;white-space:nowrap}summary:after{content:"+";font-size:20px}details[open] summary:after{content:"−"}
.badge{font-size:12px;font-weight:650;min-width:96px;text-align:center;padding:5px;border-radius:12px}.ok{background:#e1f5df;color:#175733}.bad{background:#ffeed7;color:#844100}
.expected{padding:12px 18px;background:#f0f4ea}.compare{display:grid;grid-template-columns:1fr 1fr;gap:18px;padding:18px}section{min-width:0}
pre{font:inherit;white-space:pre-wrap;background:#f6f8f5;padding:12px;border-radius:9px;margin:4px 0 14px}ul{font-size:14px;padding-left:18px}li{margin-bottom:8px}
@media(max-width:700px){main{padding:18px 10px}.compare{grid-template-columns:1fr}summary{flex-wrap:wrap;gap:8px}summary small{margin-left:0}summary:after{margin-left:auto}}
</style></head><body><main><header><small>DOCUMIND AI &nbsp; / &nbsp; PHASE C</small><h1>Retrieval evaluation</h1>
<!--summary--></header>
<!--split--><div class="scroll"><table><thead><tr><th>Metric</th><th><!--before--></th><th><!--after--></th><th>Change</th></tr></thead><!--table--></table></div>
<p>Hits require the right file and page. Citation accuracy counts individual references with the expected evidence. Coverage counts questions with at least one supporting reference. Answer evidence match checks for all required fragments in the displayed answer, even if the citation is wrong. Paraphrases can fail this literal check. Changes are in percentage points.</p>
<h2>Inspect the answers</h2><p>Pass means the answer has supporting citations and no extra unsupported citations, or correctly declines a missing answer. The evaluation set controls both scores and cases. Search and outcome filters narrow the case list only.</p>
<div class="tools"><input id="search" type="search" placeholder="Search questions and answers" aria-label="Search questions and answers">
<select id="result" aria-label="Outcome"><option value="">All outcomes</option><option>Improved</option><option>Regression</option><option>Both missed</option><option>Both passed</option></select>
<select id="kind" aria-label="Question type"><option value="">All types</option><option>prose</option><option>table</option><option>scan</option><option>missing</option></select><span id="count" role="status"></span></div>
<!--cases--></main><script>
const byId=id=>document.getElementById(id);
function filter(){
 const split=byId("split")?.value || "";
 for(const body of document.querySelectorAll("tbody"))body.hidden=body.dataset.set!==split;
 let count=0;
 for(const d of document.querySelectorAll('details')){
 d.hidden=['kind','result','split'].some(k=>byId(k)?.value && d.dataset[k]!==byId(k).value)||!d.textContent.toLowerCase().includes(byId("search").value.trim().toLowerCase());
 if(!d.hidden)count++;
 }
 byId("count").textContent=count+" shown";
}
document.addEventListener("input",filter);filter();
</script></body></html>"""

if __name__ == "__main__":
    results = Path(__file__).parent / "results"
    rows = json.loads((results / "cases.json").read_text(encoding="utf8"))
    (results / "comparison.html").write_text(render(rows), encoding="utf8")

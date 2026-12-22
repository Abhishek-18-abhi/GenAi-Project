import json

import streamlit as st
from utils.api_client import api, select_document

st.title("Document tools")
action = st.radio(
    "Tool",
    ["extract", "study", "compare"],
    horizontal=True,
    format_func={
        "extract": "Extract data",
        "study": "Flashcards and quiz",
        "compare": "Compare PDFs",
    }.get,
)
did = select_document()
other = None
if action == "compare":
    docs = {
        d["id"]: d["filename"]
        for d in api("GET", "documents")
        if d["status"] == "ready" and d["id"] != did
    }
    if not docs:
        st.info("Add a second ready PDF to compare.")
        st.stop()
    other = st.selectbox("Compare with", list(docs), format_func=docs.get)

fields_only = st.checkbox("Only labeled fields and table cells")
task = {
    "fields_only": fields_only,
    "action": action,
    "document_id": did,
    "other_id": other,
}
if st.button("Run tool", type="primary"):
    st.session_state.tool_result = (task, api("POST", "tools", json=task))
    st.session_state.deck = st.session_state.get("deck", 0) + 1
previous, data = st.session_state.get("tool_result", (None, None))
if previous != task:
    st.stop()
if data["partial"]:
    st.warning("Partial results. Limited to 500 entries or 120,000 characters per PDF.")
items = data["items"]
if not items:
    st.info("No suitable entries found.")
elif action == "extract":
    st.dataframe(items)
    st.download_button(
        "JSON",
        json.dumps(items, ensure_ascii=False, indent=2),
        "DocuMind.json",
        "application/json",
    )
    st.download_button(
        "CSV", data["csv"].encode("utf-8-sig"), "DocuMind.csv", "text/csv"
    )
elif action == "compare":

    def side(rows):
        return " / ".join(f"{r['value']} (p. {r['page']})" for r in rows)

    st.caption("Fields match by label. Reworded passages appear separately.")
    status = st.selectbox("Show", ["All", "Changed", "Left only", "Right only", "Same"])
    delta = st.checkbox("Hide unchanged values in changed fields")
    st.dataframe(
        [
            {
                "match": r["status"],
                "field": r["field"],
                "left": side(r.get("removed", r["left"]) if delta else r["left"]),
                "right": side(r.get("added", r["right"]) if delta else r["right"]),
            }
            for r in items
            if status == "All" or r["status"] == status
        ]
    )
elif st.toggle("Take quiz"):
    with st.form("quiz"):
        answers = []
        for i, c in enumerate(items):
            st.text(c["prompt"])
            label = f"Question {i + 1} · Page {c['page']}"
            key = f"{st.session_state.deck}_{i}"
            if len(c["choices"]) > 1:
                index = st.radio(
                    label,
                    range(len(c["choices"])),
                    format_func=lambda n: chr(65 + n),
                    key=key,
                    index=None,
                    horizontal=True,
                )
                for n, v in enumerate(c["choices"]):
                    st.text(chr(65 + n) + " · " + v)
                answers.append(c["choices"][index] if index is not None else "")
            else:
                answers.append(st.text_input(label, key=key))
        if st.form_submit_button("Grade quiz"):
            correct = 0
            for i, (c, a) in enumerate(zip(items, answers, strict=True)):
                if a.strip().casefold() == c["answer"].casefold():
                    correct += 1
                else:
                    st.text(f"Question {i + 1} · Page {c['page']} · {c['answer']}")
                    if c.get("evidence"):
                        st.text(c["evidence"])
            st.subheader(f"Score {correct} / {len(items)}")
else:
    for i, c in enumerate(items):
        st.text(c["prompt"])
        with st.expander(f"Reveal answer {i + 1} · Page {c['page']}"):
            st.text(c["answer"])
            if c.get("evidence"):
                st.text(c["evidence"])

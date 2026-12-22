import streamlit as st
from components.export import downloads
from utils.api_client import api, select_document

st.title("Summaries")
did = select_document()
modes = {
    "executive": "Executive brief",
    "beginner": "Beginner guide",
    "short": "Short overview",
    "detailed": "Detailed",
    "bullets": "Key points",
    "sections": "By section",
}
mode = st.radio("Format", list(modes), format_func=modes.get, horizontal=True)
if mode == "executive":
    st.caption("Key figures, risks and next steps stated in the PDF.")
elif mode == "beginner":
    st.caption("Main ideas, definitions and examples from the PDF.")
key = f"{did}_{mode}"
generate = st.button("Get summary", type="primary")
regenerate = False
if key in st.session_state:
    regenerate = st.button(
        "Regenerate summary",
        help="Uses one summary from your daily allowance. Keeps the existing version if generation fails.",
    )
if generate or regenerate:
    with st.spinner("Reading the document…"):
        st.session_state[key] = api(
            "POST", "summaries/" + did, json={"mode": mode, "regenerate": regenerate}
        )["text"]
    st.rerun()
if key in st.session_state:
    st.subheader(modes[mode])
    st.text(st.session_state[key])
    downloads(st.session_state[key], "summary")

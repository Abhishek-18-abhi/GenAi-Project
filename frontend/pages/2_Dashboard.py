import streamlit as st
from utils.api_client import api, upload_pdf

st.title("Document library")
plan = api("GET", "usage")["usage"]
with st.expander("Upload a PDF"):
    st.caption(
        f"{plan['name']} plan · Up to {plan['max_mb']} MB and {plan['max_pages']} pages per document"
    )
    file = st.file_uploader("Choose a PDF with text or an English scan", type=["pdf"])
    if st.button("Add to library", type="primary", disabled=file is None):
        if file.size > plan["max_mb"] * 1024**2:
            st.error("This PDF exceeds your plan's size limit.")
        else:
            upload_pdf(file.name, file.getvalue())
            st.rerun()
cols = st.columns(3)
cols[0].metric(
    "Uploads this month", f"{plan['documents_processed']} / {plan['monthly_documents']}"
)
cols[1].metric("Pages indexed", plan["pages_processed"])
cols[2].metric("Questions asked", plan["questions_asked"])
query = st.text_input(
    "Search library", placeholder="Search by filename", label_visibility="collapsed"
)
docs = api("GET", "documents", params={"q": query})
if not docs:
    st.info("No matches." if query else "Upload your first PDF to start reading.")
if any(d["status"] in ("pending", "processing") for d in docs):
    st.button("Refresh status")
for d in docs:
    key = d["id"]
    with st.container(border=True):
        a, b, c, e = st.columns([4, 1, 1, 1], vertical_alignment="center")
        a.text(d["filename"])
        a.caption(f"{d['page_count']} pages  ·  {d['created_at'][:10]}")
        b.badge(
            d["status"].title(),
            color={"failed": "red", "ready": "green"}.get(d["status"], "blue"),
        )
        if c.button("Chat", key="chat" + key, disabled=d["status"] != "ready"):
            st.session_state.focus = key
            st.switch_page("pages/4_Chat.py")
        with e.popover("More"):
            if st.button("Summarize", key="sum" + key, disabled=d["status"] != "ready"):
                st.session_state.focus = key
                st.switch_page("pages/5_Summaries.py")
            name = st.text_input("Filename", d["filename"], key="name" + key)
            if st.button("Rename", key="save" + key):
                api("PATCH", "documents/" + key, json={"filename": name})
                st.rerun()
            confirm = st.checkbox("Delete PDF and its chats", key="ask" + key)
            if st.button("Delete permanently", disabled=not confirm, key="del" + key):
                api("DELETE", "documents/" + key)
                st.rerun()
        if d.get("managed") and d["status"] != "ready":
            done = d["processed"]
            st.progress(done / d["page_count"], text=f"{done} pages indexed")
            action = "retry" if d["status"] == "failed" else "cancel"
            if st.button(action.title(), key=action + key):
                api("POST", f"documents/{key}/{action}")
                st.rerun()
        if d["error"]:
            st.error(d["error"])

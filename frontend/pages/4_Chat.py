import json

import streamlit as st
from components.export import downloads
from utils.api_client import api, select_document

st.title("Ask your library")
left, right = st.columns(2)
with left:
    did = select_document(True)
chats = {c["id"]: c["title"] for c in api("GET", "chat") if c["document_id"] == did}
chats = {None: "New conversation", **chats}
with right:
    key = f"chat_{did}"
    if st.session_state.pop("clear_chat", None) == key:
        st.session_state.pop(key, None)
    if selected := st.session_state.pop("selected", None):
        st.session_state[key] = selected
    cid = st.selectbox("Conversation", list(chats), format_func=chats.get, key=key)
if cid:
    with st.expander("Rename conversation"):
        title = st.text_input(
            "Conversation title", chats[cid], max_chars=70, key="title_" + cid
        ).strip()
        if st.button("Save title", disabled=not title, key="save_" + cid):
            api("PATCH", "chat/" + cid, json={"title": title})
            st.session_state["selected"] = cid
            st.rerun()
    with st.expander("Delete conversation"):
        confirm = st.checkbox(
            "Permanently delete this conversation and its messages",
            key="confirm_" + cid,
        )
        if st.button("Delete conversation", disabled=not confirm, key="delete_" + cid):
            api("DELETE", "chat/" + cid)
            st.session_state.pop("follow_" + cid, None)
            st.session_state["clear_chat"] = key
            st.rerun()
with st.expander("Answer preferences"):
    languages = [
        "English",
        "Hindi",
        "Gujarati",
        "Marathi",
        "Spanish",
        "French",
        "German",
        "Tamil",
        "Bengali",
        "Telugu",
        "Kannada",
        "Portuguese",
    ]
    lang = st.selectbox("Language", languages)
    source_lang = st.selectbox(
        "Question language for English PDFs", ["Original", *languages[1:]]
    )
    translation = None
    if source_lang != "Original":
        translation = (
            st.text_input(
                "English search translation (optional)",
                max_chars=1200,
                key="search_" + str(st.session_state.get("search_turn", 0)),
            ).strip()
            or None
        )
    beginner = st.toggle("Explain like I’m a beginner")
if st.session_state.pop("translation_notice", False):
    st.info(
        "The hosted quote model returns original excerpts. On-device translation is available in supported web browsers."
    )
messages = api("GET", "chat/" + cid) if cid else []


def render(text: str) -> None:
    # Treat model output and user content as text, preventing remote image loads.
    st.text(text)


report = ""
for message_index, message in enumerate(messages):
    with st.chat_message(message["role"]):
        render(message["content"])
        report += f"## {message['role'].title()}\n\n{message['content']}\n\n"
        for ref in message["citations"]:
            title = f"[{ref['number']}] {ref['document']} · p. {ref['page']}"
            with st.expander(title):
                st.text(ref["snippet"])
                if ref.get("chunk_id") and ref.get("document_id"):
                    key = f"{cid}-{message_index}-{ref['number']}"
                    if st.toggle("View highlighted PDF page", key="show-" + key):
                        params = {
                            "chunk_id": ref["chunk_id"],
                            "offset": ref["offset"],
                            "length": len(ref["snippet"]),
                        }
                        path = f"documents/{ref['document_id']}/pages/{ref['page']}"
                        with api("GET", path, params=params, stream=True) as page:
                            if page.headers.get("X-Highlighted") != "1":
                                st.info(
                                    "The exact highlight is unavailable. See the passage above."
                                )
                            st.image(page.content, caption=title)
                        if st.button("Prepare PDF page", key="prepare-" + key):
                            with api(
                                "GET",
                                path,
                                params=params | {"format": "pdf"},
                                stream=True,
                            ) as pdf:
                                st.download_button(
                                    "Download page",
                                    pdf.content,
                                    f"page-{ref['page']}.pdf",
                                    "application/pdf",
                                    key="save-" + key,
                                )
            report += f"{title}\n{ref['snippet']}\n\n"
if not messages:
    st.info("Ask about an argument, a figure, or a specific passage.")
else:
    with st.expander("Export conversation"):
        downloads(report, "conversation")
question = st.chat_input("Ask a question about your sources", max_chars=1200)
if messages and not question:
    for suggestion in st.session_state.get(
        "follow_" + cid, ["Summarize the key evidence."]
    ):
        if st.button(suggestion):
            question = suggestion
            source_lang, translation = "Original", None
if question:
    with st.chat_message("user"):
        render(question)
    with st.chat_message("assistant"):
        box = st.empty()
        box.text("Finding passages…")
        text = ""
        with api(
            "POST",
            "chat",
            json={
                "question": question,
                "document_id": did,
                "conversation_id": cid,
                "language": lang,
                "question_language": source_lang,
                "search_translation": translation,
                "beginner": beginner,
            },
            stream=True,
        ) as response:
            for line in response.iter_lines(chunk_size=1):
                item = json.loads(line)
                if "error" in item:
                    st.error(item["error"])
                    if item.get("status") in (402, 429):
                        st.page_link(
                            "pages/6_Billing.py",
                            label="View limits and upgrade options",
                        )
                    st.stop()
                if "conversation_id" in item:
                    cid = item["conversation_id"]
                if "delta" in item:
                    text += item["delta"]
                    box.text(text)
                if item.get("translate_from"):
                    st.session_state.translation_notice = True
                if "followups" in item:
                    st.session_state["follow_" + cid] = item["followups"]
        st.session_state.selected = cid
        st.session_state["search_turn"] = st.session_state.get("search_turn", 0) + 1
        st.rerun()

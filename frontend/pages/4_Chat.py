import json

import streamlit as st
from components.export import downloads
from components.reader import show_reader
from utils.api_client import api, api_optional, api_try, select_document
from utils.citations import position

LANGUAGES = [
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


def _items(payload) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return payload.get("items") or []
    return []


st.title("Ask your library")
left, right = st.columns(2)
with left:
    documents = api("GET", "documents")
    did = select_document(True, documents=documents)

raw_chats = [c for c in api("GET", "chat") if c["document_id"] == did]
# Show pinned conversations first while preserving order within each group.
raw_chats.sort(key=lambda c: not bool(c.get("is_pinned")))
chat_map = {c["id"]: c for c in raw_chats}
chats = {
    None: "New conversation",
    **{
        c["id"]: (f"📌 {c['title']}" if c.get("is_pinned") else c["title"])
        for c in raw_chats
    },
}
with right:
    key = f"chat_{did}"
    if st.session_state.pop("clear_chat", None) == key:
        st.session_state.pop(key, None)
    if selected := st.session_state.pop("selected", None):
        st.session_state[key] = selected
    cid = st.selectbox("Conversation", list(chats), format_func=chats.get, key=key)

if cid:
    active_chat = chat_map.get(cid, {})
    is_pinned = bool(active_chat.get("is_pinned"))
    raw_title = active_chat.get("title") or chats[cid]
    pin_col, _ = st.columns([1, 3])
    if pin_col.button(
        "Unpin conversation" if is_pinned else "Pin conversation",
        key="pin_" + cid,
    ):
        api("PATCH", "chat/" + cid, json={"is_pinned": not is_pinned})
        st.session_state["selected"] = cid
        st.rerun()
    with st.expander("Rename conversation"):
        title = st.text_input(
            "Conversation title", raw_title, max_chars=70, key="title_" + cid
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

prefs = (st.session_state.get("me") or {}).get("preferences") or {}
default_lang = prefs.get("language", "English")
default_lang_idx = LANGUAGES.index(default_lang) if default_lang in LANGUAGES else 0
default_beginner = bool(prefs.get("beginner", False))

with st.expander("Answer preferences"):
    lang = st.selectbox("Language", LANGUAGES, index=default_lang_idx)
    source_lang = st.selectbox(
        "Question language for English PDFs", ["Original", *LANGUAGES[1:]]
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
    beginner = st.toggle("Explain like I’m a beginner", value=default_beginner)

with st.expander("Saved answers"):
    saved_answers = _items(api_optional("GET", "messages/saved", default=[]))
    if not saved_answers:
        st.caption("Save helpful answers to revisit them here.")
    for saved in saved_answers:
        sid = str(saved.get("id", ""))
        with st.container(border=True):
            st.text(saved.get("content", ""))
            if saved.get("conversation_title"):
                st.caption(saved["conversation_title"])
            if sid and st.button("Unsave", key="unsave_saved_" + sid):
                ok, _, err = api_try(
                    "PATCH", f"messages/{sid}", json={"is_saved": False}
                )
                if ok:
                    st.rerun()
                else:
                    st.error(err or "Could not unsave answer.")

if st.session_state.pop("translation_notice", False):
    st.info(
        "The hosted quote model returns original excerpts. On-device translation is available in supported web browsers."
    )
messages = api("GET", "chat/" + cid) if cid else []


def render(text: str) -> None:
    # Treat model output and user content as text, preventing remote image loads.
    st.text(text)


panel = thread = st
if did and st.toggle("Read alongside chat", key=f"read_{did}"):
    reader, panel = st.columns([6, 5])
    with reader:
        show_reader(next(d for d in documents if d["id"] == did))
    thread = panel.container(height=530, autoscroll=True)
else:
    st.session_state.pop("reader_page_cache", None)

report = ""
for message_index, message in enumerate(messages):
    with thread.chat_message(message["role"]):
        render(message["content"])
        if message["role"] == "assistant" and message.get("evidence_status") in {
            "supported", "partial", "unsupported"
        }:
            st.caption("Evidence match · " + message["evidence_status"].capitalize())
        if message["role"] == "assistant" and message.get("latency_ms") is not None:
            st.caption(f"Answered in {float(message['latency_ms']) / 1000.0:.1f}s")
        report += f"## {message['role'].title()}\n\n{message['content']}\n\n"
        for ref in message["citations"]:
            title = f"[{ref['number']}] {ref['document']} · {position(ref)}"
            with st.expander(title):
                st.text(ref["snippet"])
                if ref.get("chunk_id") and ref.get("document_id"):
                    key = f"{cid}-{message_index}-{ref['number']}"
                    if ref.get("source_format", "pdf") != "pdf":
                        if st.toggle("Read source text", key="show-" + key):
                            path = f"intelligence/pages/{ref['document_id']}/{ref['page']}"
                            source = api_optional("GET", path, default={})
                            if source and source.get("content"):
                                st.text(source["content"])
                            else:
                                st.info("Source text unavailable. See the cited excerpt above.")
                    elif st.toggle("View highlighted PDF page", key="show-" + key):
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
                            st.image(page.content, caption=title, alt=title)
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
        mid = message.get("id")
        if message["role"] == "assistant" and mid:
            mid_str = str(mid)
            is_saved = bool(message.get("is_saved"))
            fb = message.get("feedback")
            is_up = fb in ("up", 1, "positive")
            is_down = fb in ("down", -1, "negative")
            a1, a2, a3, _ = st.columns([1.2, 0.7, 0.7, 4])
            if a1.button(
                "Saved" if is_saved else "Save answer",
                key="save_msg_" + mid_str,
            ):
                ok, _, err = api_try(
                    "PATCH", f"messages/{mid_str}", json={"is_saved": not is_saved}
                )
                if ok:
                    st.rerun()
                else:
                    st.error(err or "Could not update saved state.")
            if a2.button(
                "👍✓" if is_up else "👍",
                key="up_msg_" + mid_str,
                help="Helpful answer",
            ):
                ok, _, err = api_try(
                    "PATCH",
                    f"messages/{mid_str}",
                    json={"feedback": None if is_up else "up"},
                )
                if ok:
                    st.rerun()
                else:
                    st.error(err or "Could not save feedback.")
            if a3.button(
                "👎✓" if is_down else "👎",
                key="down_msg_" + mid_str,
                help="Needs improvement",
            ):
                ok, _, err = api_try(
                    "PATCH",
                    f"messages/{mid_str}",
                    json={"feedback": None if is_down else "down"},
                )
                if ok:
                    st.rerun()
                else:
                    st.error(err or "Could not save feedback.")

if not messages:
    thread.info("Ask about an argument, a figure, or a specific passage.")
else:
    with panel.expander("Export conversation"):
        downloads(report, "conversation")
question = panel.chat_input("Ask a question about your sources", max_chars=1200)
if messages and not question:
    for suggestion in st.session_state.get(
        "follow_" + cid, ["Summarize the key evidence."]
    ):
        if panel.button(suggestion):
            question = suggestion
            source_lang, translation = "Original", None
if question:
    with thread.chat_message("user"):
        render(question)
    with thread.chat_message("assistant"):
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

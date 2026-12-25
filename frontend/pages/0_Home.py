"""Personalized Home dashboard with stats, quick actions, and notifications."""

import streamlit as st
from utils.api_client import api_optional, api_try


def _format_storage(num_bytes: float | int) -> str:
    value = max(0.0, float(num_bytes or 0))
    if value >= 1024**3:
        return f"{value / 1024**3:.1f} GB"
    if value >= 1024**2:
        return f"{value / 1024**2:.1f} MB"
    if value >= 1024:
        return f"{value / 1024:.0f} KB"
    return f"{int(value)} B"


def _items(payload) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return payload.get("items") or []
    return []


me = st.session_state.get("me") or api_optional("GET", "auth/me", default={}) or {}
display_name = (me.get("name") or "Reader").strip() or "Reader"

st.title(f"Welcome back, {display_name}")
st.caption("Your reading workspace at a glance.")

dash = api_optional("GET", "dashboard", default=None)
usage_payload = api_optional("GET", "usage", default=None) or {}
plan = usage_payload.get("usage") or (dash.get("usage") if isinstance(dash, dict) else {}) or {}
activity = usage_payload.get("activity") or {}

if isinstance(dash, dict):
    docs = dash.get("recent_documents") or dash.get("documents") or []
    favorites = dash.get("favorites") or [d for d in docs if d.get("is_favorite")]
    raw_cont = dash.get("continue_reading")
    continue_docs = raw_cont if isinstance(raw_cont, list) else ([raw_cont] if raw_cont else [])
    recent_chats = dash.get("recent_conversations") or dash.get("conversations") or []
    stats = dash.get("stats") or {}
else:
    docs = _items(api_optional("GET", "documents", default=[]))
    favorites = [d for d in docs if d.get("is_favorite")]
    continue_docs = [d for d in docs if d.get("last_opened_at") or d.get("status") == "ready"][:3]
    recent_chats = _items(api_optional("GET", "chat", default=[]))[:5]
    stats = {}

total_docs = stats.get("documents", stats.get("document_count", len(docs)))
total_pages = stats.get("pages", stats.get("page_count", plan.get("pages_processed", 0)))
total_questions = stats.get(
    "questions", stats.get("question_count", plan.get("questions_asked", 0))
)
storage_bytes = stats.get("storage_bytes", activity.get("storage_bytes", 0))

m1, m2, m3, m4 = st.columns(4)
m1.metric("Documents", total_docs)
m2.metric("Pages", total_pages)
m3.metric("Questions", total_questions)
m4.metric("Storage", _format_storage(storage_bytes))

if plan:
    doc_limit = int(plan.get("monthly_documents") or 0)
    doc_used = int(plan.get("documents_processed") or 0)
    q_limit = int(plan.get("monthly_questions") or 0)
    q_used = int(plan.get("questions_asked") or 0)
    stored_mb = float(plan.get("stored_mb") or 0)
    used_mb = float(storage_bytes or 0) / (1024**2)

    p_cols = st.columns(3)
    if doc_limit > 0:
        p_cols[0].progress(
            min(1.0, doc_used / doc_limit),
            text=f"Documents: {doc_used} / {doc_limit}",
        )
    if q_limit > 0:
        p_cols[1].progress(
            min(1.0, q_used / q_limit),
            text=f"Questions: {q_used} / {q_limit}",
        )
    elif plan.get("name"):
        p_cols[1].caption(f"Questions this month: {q_used} (Unlimited)")
    if stored_mb > 0:
        p_cols[2].progress(
            min(1.0, used_mb / stored_mb),
            text=f"Storage: {used_mb:.1f} / {stored_mb:.0f} MB",
        )

st.subheader("Quick actions")
q1, q2, q3, q4 = st.columns(4)
if q1.button("Open Library", icon=":material/library_books:", use_container_width=True):
    st.switch_page("pages/2_Dashboard.py")
if q2.button("Start Chat", icon=":material/forum:", type="primary", use_container_width=True):
    st.switch_page("pages/4_Chat.py")
if q3.button("Summaries", icon=":material/subject:", use_container_width=True):
    st.switch_page("pages/5_Summaries.py")
if q4.button("Tools", icon=":material/build:", use_container_width=True):
    st.switch_page("pages/9_Tools.py")

if continue_docs:
    st.subheader("Continue reading")
    c_cols = st.columns(min(3, len(continue_docs)))
    for idx, doc in enumerate(continue_docs[:3]):
        with c_cols[idx]:
            with st.container(border=True):
                st.markdown(f"**{doc.get('filename', 'Document')}**")
                pages = doc.get("page_count", 0)
                opened = (doc.get("last_opened_at") or doc.get("created_at") or "")[:10]
                st.caption(f"{pages} pages · {opened}" if opened else f"{pages} pages")
                if doc.get("category"):
                    st.badge(str(doc["category"]), color="blue")
                if st.button(
                    "Continue",
                    key="home_cont_" + str(doc["id"]),
                    disabled=doc.get("status", "ready") != "ready",
                ):
                    st.session_state.focus = doc["id"]
                    st.switch_page("pages/4_Chat.py")

left_col, right_col = st.columns(2)
with left_col:
    st.subheader("Favorites")
    if not favorites:
        st.caption("Star documents in your Library to pin them here.")
    for doc in favorites[:5]:
        with st.container(border=True):
            a, b = st.columns([4, 1], vertical_alignment="center")
            a.markdown(f"**★ {doc.get('filename', 'Document')}**")
            a.caption(f"{doc.get('page_count', 0)} pages")
            if b.button(
                "Chat",
                key="home_fav_" + str(doc["id"]),
                disabled=doc.get("status", "ready") != "ready",
            ):
                st.session_state.focus = doc["id"]
                st.switch_page("pages/4_Chat.py")

    st.subheader("Recent documents")
    if not docs:
        st.caption("Upload a PDF in the Library to start reading.")
    for doc in docs[:5]:
        with st.container(border=True):
            a, b = st.columns([4, 1], vertical_alignment="center")
            a.markdown(f"**{doc.get('filename', 'Document')}**")
            created = (doc.get("created_at") or "")[:10]
            a.caption(f"{doc.get('page_count', 0)} pages · {created}" if created else f"{doc.get('page_count', 0)} pages")
            if b.button(
                "Open",
                key="home_doc_" + str(doc["id"]),
                disabled=doc.get("status", "ready") != "ready",
            ):
                st.session_state.focus = doc["id"]
                st.switch_page("pages/4_Chat.py")

with right_col:
    st.subheader("Recent conversations")
    if not recent_chats:
        st.caption("Start a chat to ask questions across your PDFs.")
    for conv in recent_chats[:5]:
        with st.container(border=True):
            a, b = st.columns([4, 1], vertical_alignment="center")
            title = conv.get("title") or "Untitled conversation"
            prefix = "📌 " if conv.get("is_pinned") else ""
            a.markdown(f"**{prefix}{title}**")
            updated = (conv.get("updated_at") or conv.get("created_at") or "")[:10]
            if updated:
                a.caption(updated)
            if b.button("Open", key="home_chat_" + str(conv["id"])):
                st.session_state.selected = conv["id"]
                if conv.get("document_id"):
                    st.session_state.focus = conv["document_id"]
                st.switch_page("pages/4_Chat.py")

    st.subheader("Notifications")
    notifs = _items(api_optional("GET", "notifications", default=[]))
    unread = [n for n in notifs if not (n.get("read_at") or n.get("is_read"))]
    if unread:
        st.caption(f"{len(unread)} unread")
    if not notifs:
        st.caption("You are all caught up.")
    for note in notifs[:5]:
        nid = str(note.get("id", ""))
        is_read = bool(note.get("read_at") or note.get("is_read"))
        with st.container(border=True):
            a, b = st.columns([4, 1], vertical_alignment="center")
            label = note.get("title") or note.get("message") or "Notification"
            a.markdown(label if is_read else f"**{label}**")
            if note.get("body") or (note.get("title") and note.get("message")):
                a.caption(note.get("body") or note.get("message"))
            if not is_read and nid:
                if b.button("Mark read", key="notif_read_" + nid):
                    ok, _, err = api_try("PATCH", f"notifications/{nid}/read")
                    if ok:
                        st.rerun()
                    else:
                        st.warning(err or "Could not update notification.")

"""Personal read receipts and separate, role-scoped support workload."""

import streamlit as st
from utils.api_client import api_try


def notifications(*, triage=False):
    if triage:
        ok, queue, _ = api_try("GET", "admin/notifications")
        if ok:
            st.caption(
                f"Open support tickets: {queue['open_tickets']} · "
                f"Open Team Plan Inquiries: {queue['open_inquiries']}"
            )
        else:
            st.caption("Support counts unavailable.")
    st.subheader("Notifications")
    ok, data, err = api_try("GET", "notifications")
    if not ok:
        st.warning(err or "Notifications unavailable. Please retry.")
        return
    notifs = data if isinstance(data, list) else data.get("items", [])
    unread = [n for n in notifs if not (n.get("read_at") or n.get("is_read"))]
    if unread:
        st.caption(f"{len(unread)} unread")
        if st.button("Mark all read", key="notif_mark_all"):
            ok, _, err = api_try("POST", "notifications/read-all")
            if ok:
                st.rerun()
            else:
                st.warning(err or "Could not update notifications.")
    if not notifs:
        st.caption("You are all caught up.")
    for note in notifs:
        nid = str(note.get("id", ""))
        is_read = bool(note.get("read_at") or note.get("is_read"))
        with st.container(border=True):
            a, b = st.columns([4, 1], vertical_alignment="center")
            label = note.get("title") or note.get("message") or "Notification"
            a.text(label if is_read else f"Unread · {label}")
            if note.get("body") or (note.get("title") and note.get("message")):
                a.text(note.get("body") or note.get("message"))
            if not is_read and nid:
                if b.button("Mark read", key="notif_read_" + nid):
                    ok, _, err = api_try("PATCH", f"notifications/{nid}/read")
                    if ok:
                        st.rerun()
                    else:
                        st.warning(err or "Could not update notification.")

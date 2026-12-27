"""Ticket inbox shared by customers and support, plus notification publishing."""

from datetime import UTC, datetime
from urllib.parse import quote, urlencode

import streamlit as st
from utils.api_client import api_optional, api_try

STATUSES = ["open", "in_progress", "awaiting_user", "resolved", "closed"]
PRIORITIES = ["low", "normal", "high", "urgent"]
KINDS = {
    "general": "General announcement",
    "feature": "New feature",
    "maintenance": "Maintenance notice",
    "important": "Important update",
    "subscription": "Subscription update",
}


def _label(value):
    return value.replace("_", " ").capitalize()


def _save(method, path, data=None):
    ok, _, error = api_try(method, path, json=data)
    if ok:
        st.rerun()
    else:
        st.warning(error or "Could not save changes.")


def _pager(offset, key, size, more):
    left, right = st.columns(2)
    if offset and left.button("Previous", key=key + "_prev"):
        st.session_state[key] = offset - size
        st.rerun()
    if more and right.button("Next", key=key + "_next"):
        st.session_state[key] = offset + size
        st.rerun()


def _thread(path, tid):
    if not st.checkbox("Conversation history", key="thread_" + tid):
        return
    key = "before_" + tid
    before = st.session_state.get(key)
    data = api_optional(
        "GET", path + "/replies" + ("?before=" + str(before) if before else "")
    )
    if data is None:
        st.warning("Replies unavailable.")
        return
    rows = data["items"]
    if not rows:
        st.caption("No further replies.")
    for row in rows:
        st.caption(
            ("Support" if row["from_admin"] else "User") + " · " + row["created_at"]
        )
        st.text(row["message"])
    if data.get("more") and st.button("Earlier replies", key="older_" + tid):
        st.session_state[key] = rows[0]["id"]
        st.rerun()
    if before and st.button("Latest replies", key="latest_" + tid):
        del st.session_state[key]
        st.rerun()


def tickets(display_email=None):
    admin = display_email is not None
    path = "admin/tickets" if admin else "tickets"
    key = path + "_offset"
    query = {}
    if admin:
        q = st.text_input("Search tickets", max_chars=200)
        left, right = st.columns(2)
        status = left.selectbox(
            "Filter by status", ["all", *STATUSES], format_func=_label
        )
        priority = right.selectbox(
            "Filter by priority", ["all", *PRIORITIES], format_func=_label
        )
        query = {
            k: v
            for k, v in {"q": q, "status": status, "priority": priority}.items()
            if v and v != "all"
        }
        if st.session_state.get("ticket_filters") != query:
            st.session_state["ticket_filters"] = query
            st.session_state[key] = 0
    offset = st.session_state.get(key, 0)
    if offset:
        query["offset"] = offset
    payload = api_optional("GET", path + ("?" + urlencode(query) if query else ""))
    if payload is None:
        st.info("Support tickets are not available yet.")
        return
    if not payload["items"]:
        st.caption("No support tickets found.")
    for ticket in payload["items"]:
        tid = str(ticket["id"])
        endpoint = "tickets/" + quote(tid, safe="")
        status = ticket["status"]
        priority = ticket.get("priority", "normal")
        with st.container(border=True):
            st.text(ticket["subject"])
            if admin:
                st.text(display_email(ticket.get("user_email") or ticket.get("email")))
            st.caption(
                f"{_label(status)} · {_label(priority)} priority · {ticket.get('category', 'Other')} · {ticket.get('created_at', '')}"
            )
            st.text(ticket["message"])
            if ticket.get("admin_note"):
                st.caption("Latest support reply")
                st.text(ticket["admin_note"])
            _thread(endpoint, tid)
            if admin:
                left, right = st.columns(2)
                chosen = left.selectbox(
                    "Status",
                    STATUSES,
                    index=STATUSES.index(status),
                    key="admin_ticket_status_" + tid,
                )
                urgency = right.selectbox(
                    "Priority",
                    PRIORITIES,
                    index=PRIORITIES.index(priority),
                    format_func=_label,
                    key="urgency_" + tid,
                )
                note = st.text_area(
                    "Reply to user (optional)",
                    max_chars=4000,
                    key=f"reply_{tid}_{ticket.get('updated_at')}",
                )
                changes = {"status": chosen}
                if urgency != priority:
                    changes["priority"] = urgency
                if note.strip():
                    changes["admin_note"] = note.strip()
                sensitive = bool(note.strip()) or chosen == "closed"
                confirmed = not sensitive or st.checkbox(
                    "Confirm ticket update and any reply", key="confirm_" + tid
                )
                if st.button(
                    "Update status",
                    key="admin_ticket_update_" + tid,
                    disabled=not confirmed,
                ):
                    _save("PATCH", "admin/" + endpoint, changes)
            elif status != "closed":
                reply = st.text_area(
                    "Reply",
                    max_chars=4000,
                    key=f"reply_{tid}_{ticket.get('updated_at')}",
                )
                if st.button(
                    "Send reply", key="send_" + tid, disabled=not reply.strip()
                ):
                    _save("POST", endpoint + "/replies", {"message": reply})
                if st.checkbox(
                    "I want to close this ticket", key="close_" + tid
                ) and st.button("Close ticket", key="end_" + tid):
                    _save("POST", endpoint + "/close")
    _pager(offset, key, 50, payload.get("more"))


def announcements():
    path = "admin/announcements"
    key = "news_offset"
    offset = st.session_state.get(key, 0)
    result = api_optional("GET", path + "?offset=" + str(offset))
    if result is None:
        st.warning("Announcement history unavailable.")
        return
    entries = {item["id"]: item for item in result["items"]}
    selected = st.selectbox(
        "Announcement",
        ["", *entries],
        format_func=lambda i: (
            entries[i]["status"] + " · " + entries[i]["title"]
            if i
            else "New announcement"
        ),
    )
    _pager(offset, key, 20, result.get("more"))
    item = entries.get(selected, {})
    if item.get("archived"):
        st.text(item["body"])
        return
    endpoint = path + "/" + quote(selected, safe="") if selected else path
    suffix = str(item.get("updated_at", selected))
    title = st.text_input(
        "Announcement title",
        value=item.get("title", ""),
        max_chars=140,
        key="title" + suffix,
    )
    body = st.text_area(
        "Message", value=item.get("body", ""), max_chars=4000, key="body" + suffix
    )
    kind = st.selectbox(
        "Type",
        list(KINDS),
        format_func=KINDS.get,
        index=list(KINDS).index(item.get("kind", "general")),
        key="kind" + suffix,
    )
    plans = ["All", "Free", "Pro", "Business"]
    audience = st.selectbox(
        "Audience",
        plans,
        index=plans.index(item.get("audience", "All")),
        key="audience" + suffix,
    )
    action = st.selectbox(
        "Publication",
        ["draft", "publish", "schedule"],
        index={"Scheduled": 2, "Published": 1}.get(item.get("status"), 0),
        format_func=lambda v: {
            "draft": "Save draft",
            "publish": "Publish now",
            "schedule": "Schedule",
        }[v],
        key="publish" + suffix,
    )
    data = {
        "title": title,
        "body": body,
        "kind": kind,
        "audience": audience,
        "action": action,
    }
    for field, label, enabled in [
        ("publish_at", "Publication", action == "schedule"),
        (
            "expires_at",
            "Expiry",
            st.checkbox(
                "Set expiry", value=bool(item.get("expires_at")), key="expires" + suffix
            ),
        ),
    ]:
        if enabled:
            stamp = (
                datetime.fromisoformat(item[field]).astimezone(UTC)
                if item.get(field)
                else datetime.now(UTC)
            )
            left, right = st.columns(2)
            day = left.date_input(
                label + " date (UTC)", stamp.date(), key=field + "day" + suffix
            )
            hour = right.time_input(
                label + " time (UTC)",
                stamp.time().replace(second=0, microsecond=0),
                key=field + "hour" + suffix,
            )
            data[field] = datetime.combine(day, hour, tzinfo=UTC).isoformat()
    with st.container(border=True):
        st.caption("Notification preview")
        st.text(title)
        st.text(body)
    if st.checkbox(
        "Confirm publication settings. Drafts are hidden from readers.",
        key="news_confirm" + suffix,
    ) and st.button("Save changes", key="news_save"):
        _save("PATCH" if selected else "POST", endpoint, data)
    if (
        selected
        and st.checkbox(
            "Remove this announcement from all inboxes", key="archive" + suffix
        )
        and st.button("Archive announcement")
    ):
        _save("POST", endpoint + "/archive")

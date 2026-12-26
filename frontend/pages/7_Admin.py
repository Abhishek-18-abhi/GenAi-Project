import csv
import io
import unicodedata
from urllib.parse import quote, urlencode

import streamlit as st
from utils.api_client import api, api_optional, api_try

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")


def _mask_email(value: str | None) -> str:
    if not value:
        return "—"
    cleaned = value.strip()
    if "@" not in cleaned:
        return "***"
    local, domain = cleaned.rsplit("@", 1)
    if not local:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


def _safe_csv_cell(value: object) -> object:
    if not isinstance(value, str):
        return value
    if value.startswith(("\t", "\r", "\n")):
        return "'" + value
    normalized = unicodedata.normalize("NFKC", value).lstrip(" \t\r\n\ufeff\u200b")
    while normalized and (ord(normalized[0]) < 32 or ord(normalized[0]) == 127):
        normalized = normalized[1:]
    if normalized.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + value
    return value


def _rows_to_csv(rows: list[dict]) -> str:
    columns: list[str] = []
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_safe_csv_cell(row.get(col, "")) for col in columns])
    return buf.getvalue()


if st.session_state.get("me", {}).get("role") != "admin":
    st.error("Administrator access required.")
    st.stop()

st.title("Admin dashboard")
mask_col, note_col = st.columns([1, 3])
mask_emails = mask_col.checkbox("Mask emails", value=False, key="admin_mask_emails")
note_col.caption(
    "Masking covers email fields in this view and audit CSV only; it is not full anonymization "
    "and preserves original database records."
)


def _display_email(value: str | None) -> str:
    if not value:
        return "—"
    return _mask_email(value) if mask_emails else value


data = api("GET", "admin")
users_metric, inquiries_metric = st.columns(2)
users_metric.metric("Registered users", data["users"])
inquiries_metric.metric("Open plan inquiries", data.get("open_inquiries", 0))

st.subheader("User directory")
with st.form("admin_user_search"):
    query = st.text_input("Search by name or email", max_chars=320, key="admin_user_query_input")
    search = st.form_submit_button("Search users")
if search:
    st.session_state.admin_user_query = query.strip()
    st.session_state.admin_user_offset = 0
    st.session_state.pop("admin_pro_pending", None)
    st.rerun()

user_offset = st.session_state.get("admin_user_offset", 0)
user_query = st.session_state.get("admin_user_query", "")
users = api("GET", "admin/users?" + urlencode({"offset": user_offset, "q": user_query}))
pending = st.session_state.get("admin_pro_pending")
if pending:
    action = "Grant" if pending["enabled"] else "Revoke"
    st.warning(f"{action} complimentary Pro access for this user?")
    st.text(_display_email(pending["email"]))
    st.text_input("Reason (optional, saved to audit log)", max_chars=240, key="admin_pro_reason")
    if st.button("Confirm Pro change"):
        payload = {"enabled": pending["enabled"]}
        reason = st.session_state.get("admin_pro_reason", "").strip()
        if reason:
            payload["reason"] = reason
        result = api("PATCH", "admin/users/" + quote(pending["id"], safe="") + "/pro",
                     json=payload)
        if result.get("ok") is True:
            st.session_state.pop("admin_pro_pending", None)
            st.session_state.pop("admin_pro_reason", None)
            st.rerun()
        st.error("The Pro access change could not be saved. Please retry.")
    if st.button("Cancel Pro change"):
        st.session_state.pop("admin_pro_pending", None)
        st.session_state.pop("admin_pro_reason", None)
        st.rerun()
if not users["items"]:
    st.caption("No matching users.")
for user in users["items"]:
    with st.container(border=True):
        st.text(user["name"])
        st.text(_display_email(user["email"]))
        st.caption(f"{user['plan']} · {'Complimentary' if user['complimentary'] else 'Standard'} · "
                   f"{'Verified' if user['verified'] else 'Email unverified'}")
        if user["complimentary"] or user["can_grant"]:
            label = "Revoke Pro" if user["complimentary"] else "Grant Pro"
            if st.button(label, key="admin_pro_" + str(user["id"]), disabled=bool(pending)):
                st.session_state.admin_pro_pending = {
                    "id": str(user["id"]), "email": user["email"],
                    "enabled": not user["complimentary"],
                }
                st.rerun()
if user_offset and st.button("Previous users"):
    st.session_state.admin_user_offset = max(0, user_offset - 20)
    st.session_state.pop("admin_pro_pending", None)
    st.rerun()
if users["more"] and st.button("Next users"):
    st.session_state.admin_user_offset = user_offset + 20
    st.session_state.pop("admin_pro_pending", None)
    st.rerun()

open_inquiries = int(data.get("open_inquiries", 0))
st.subheader(
    f"Team Plan Inquiries ({open_inquiries} open)"
    if open_inquiries
    else "Team Plan Inquiries (0 open)"
)
if not st.session_state.get("admin_inbox_open"):
    if st.button("Open inquiry inbox"):
        st.session_state.admin_inbox_open = True
        st.rerun()
else:
    if st.button("Close inquiry inbox"):
        st.session_state.pop("admin_inbox_open", None)
        st.session_state.pop("inquiry_offset", None)
        st.session_state.pop("inquiry_status", None)
        st.rerun()
    inquiry_status = st.selectbox(
        "Filter inquiries",
        ["open", "handled", "all"],
        format_func=lambda s: s.title(),
        key="inquiry_status",
    )
    inquiry_offset = st.session_state.get("inquiry_offset", 0)
    inbox = api(
        "GET",
        "admin/inquiries?" + urlencode({"offset": inquiry_offset, "status": inquiry_status}),
    )
    if not inbox["items"]:
        st.caption("No inquiries match this filter.")
    for item in inbox["items"]:
        with st.container(border=True):
            handled = item["handled"]
            st.caption("Handled" if handled else "Open")
            st.text(f"Reply email: {_display_email(item['email'])}")
            st.text(f"Organization: {item.get('organization') or '—'}")
            st.text(f"Team size: {item['team_size']}")
            st.text(f"Received: {item['created_at']}")
            st.text(item["message"])
            inquiry_id = str(item["id"])
            if st.button("Mark open" if handled else "Mark handled", key=f"inquiry_{inquiry_id}"):
                result = api("PATCH", "admin/inquiries/" + quote(inquiry_id, safe=""),
                             json={"handled": not handled})
                if result.get("ok"):
                    st.rerun()
                st.error("The inquiry could not be updated. Please retry.")
    if inquiry_offset and st.button("Previous inquiries"):
        st.session_state.inquiry_offset = max(0, inquiry_offset - 20)
        st.rerun()
    if inbox["more"] and st.button("Next inquiries"):
        st.session_state.inquiry_offset = inquiry_offset + 20
        st.rerun()

st.subheader("Admin audit log")
audit_offset = st.session_state.get("audit_offset", 0)
audit_data = api("GET", f"admin/audit?offset={audit_offset}")
if not audit_data["items"]:
    st.caption("No admin actions recorded yet.")
audit_rows = []
for entry in audit_data["items"]:
    details = entry.get("details") or {}
    label = "Granted Pro" if entry["action"] == "pro.grant" else "Revoked Pro" if entry["action"] == "pro.revoke" else entry["action"]
    actor_display = _display_email(entry.get("actor_email"))
    target_display = (
        _display_email(details["target_email"])
        if details.get("target_email")
        else (details.get("target_user_id") or "—")
    )
    audit_rows.append(
        {
            "created_at": entry.get("created_at", ""),
            "action": label,
            "actor": actor_display,
            "target": target_display,
            "reason": details.get("reason", ""),
        }
    )
    with st.container(border=True):
        st.caption(f"{label} · {entry['created_at']}")
        st.text(f"Actor: {actor_display}")
        st.text(f"Target: {target_display}")
        if details.get("reason"):
            st.text(f"Reason: {details['reason']}")
if audit_rows:
    st.download_button(
        "Download audit CSV",
        _rows_to_csv(audit_rows),
        "admin-audit.csv",
        "text/csv",
        key="admin_audit_csv",
    )
if audit_offset and st.button("Previous audit entries"):
    st.session_state.audit_offset = max(0, audit_offset - 20)
    st.rerun()
if audit_data["more"] and st.button("Next audit entries"):
    st.session_state.audit_offset = audit_offset + 20
    st.rerun()

with st.expander("Analytics"):
    if not st.session_state.get("admin_analytics_open"):
        if st.button("Load analytics", key="admin_analytics_open_btn"):
            st.session_state.admin_analytics_open = True
            st.rerun()
    else:
        analytics = api_optional("GET", "admin/analytics", default=None)
        if analytics is None:
            st.info("Analytics are not available yet.")
        else:
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("DAU", str(analytics.get("dau", 0)))
            c2.metric("MAU", str(analytics.get("mau", 0)))
            conv = analytics.get("conversion") or {}
            c3.metric("Simulated", str(conv.get("simulated", analytics.get("simulated_users", 0))))
            c4.metric(
                "Complimentary / Paid",
                f"{conv.get('complimentary', analytics.get('complimentary_users', 0))} / "
                f"{conv.get('paid', analytics.get('paid_users', 0))}",
            )
            idx = analytics.get("indexing") or {}
            lat = analytics.get("latency") or {}
            i1, i2, i3 = st.columns(3)
            i1.metric("Indexed documents", str(idx.get("ready", analytics.get("indexed_documents", 0))))
            i2.metric("Latency p50", f"{lat.get('p50_ms', analytics.get('latency_p50_ms', 0))} ms")
            i3.metric("Latency p95", f"{lat.get('p95_ms', analytics.get('latency_p95_ms', 0))} ms")

with st.expander("Support Tickets"):
    if not st.session_state.get("admin_tickets_open"):
        if st.button("Load support tickets", key="admin_tickets_open_btn"):
            st.session_state.admin_tickets_open = True
            st.rerun()
    else:
        tickets_payload = api_optional("GET", "admin/tickets", default=None)
        if tickets_payload is None:
            st.info("Support tickets are not available yet.")
        else:
            ticket_items = (
                tickets_payload
                if isinstance(tickets_payload, list)
                else tickets_payload.get("items", [])
            )
            if not ticket_items:
                st.caption("No support tickets found.")
            ticket_statuses = ["open", "in_progress", "resolved", "closed"]
            for ticket in ticket_items:
                tid = str(ticket.get("id") or "")
                t_status = str(ticket.get("status") or "open").lower()
                if t_status not in ticket_statuses:
                    t_status = "open"
                with st.container(border=True):
                    st.caption(
                        f"{ticket.get('subject') or 'Ticket'} · "
                        f"{_display_email(ticket.get('email'))} · {ticket.get('created_at') or ''}"
                    )
                    if ticket.get("message"):
                        st.text(str(ticket["message"]))
                    scol, bcol = st.columns([2, 1])
                    chosen = scol.selectbox(
                        "Status",
                        ticket_statuses,
                        index=ticket_statuses.index(t_status),
                        key=f"admin_ticket_status_{tid}",
                    )
                    if bcol.button("Update status", key=f"admin_ticket_update_{tid}"):
                        ok, _, err = api_try(
                            "PATCH",
                            "admin/tickets/" + quote(tid, safe=""),
                            json={"status": chosen},
                        )
                        if ok:
                            st.success(f"Ticket updated to {chosen}.")
                            st.rerun()
                        else:
                            st.warning(err or "Could not update ticket status.")

with st.expander("Platform Settings"):
    if not st.session_state.get("admin_platform_open"):
        if st.button("Load platform settings", key="admin_platform_open_btn"):
            st.session_state.admin_platform_open = True
            st.rerun()
    else:
        psettings = api_optional("GET", "admin/platform/settings", default=None)
        if psettings is None:
            st.info("Platform settings are not available yet.")
        else:
            with st.form("admin_platform_settings_form"):
                maintenance = st.toggle(
                    "Maintenance mode",
                    value=bool(psettings.get("maintenance_mode", False)),
                    key="admin_platform_maintenance",
                )
                announcement = st.text_area(
                    "Platform announcement",
                    value=str(psettings.get("announcement") or ""),
                    max_chars=500,
                    key="admin_platform_announcement",
                )
                upload_limit = st.number_input(
                    "Upload limit override (MB, 0 = plan default)",
                    min_value=0,
                    max_value=500,
                    value=int(psettings.get("upload_limit_mb") or 0),
                    key="admin_platform_upload_limit",
                )
                if st.form_submit_button("Save platform settings"):
                    ok, _, err = api_try(
                        "PATCH",
                        "admin/platform/settings",
                        json={
                            "maintenance_mode": maintenance,
                            "announcement": announcement.strip(),
                            "upload_limit_mb": int(upload_limit),
                        },
                    )
                    if ok:
                        st.success("Platform settings saved.")
                        st.rerun()
                    else:
                        st.warning(err or "Could not save platform settings.")

with st.expander("Proposed Plan Feature Matrix"):
    st.badge("Proposal Only", color="orange")
    st.caption(
        "Proposal Only — illustrative plan comparison for review; does not change active billing limits."
    )
    if not st.session_state.get("admin_matrix_open"):
        if st.button("Load proposed plan matrix", key="admin_matrix_open_btn"):
            st.session_state.admin_matrix_open = True
            st.rerun()
    else:
        matrix = api_optional("GET", "admin/subscription-matrix", default=None)
        if matrix is None:
            st.info("Proposed plan feature matrix is not available yet.")
        else:
            rows = matrix if isinstance(matrix, list) else matrix.get("items", matrix.get("rows", []))
            if rows:
                st.dataframe(rows, use_container_width=True, hide_index=True)
            else:
                st.caption("No matrix rows returned.")

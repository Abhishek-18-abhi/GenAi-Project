import csv
import io
import unicodedata
from urllib.parse import quote, urlencode

import streamlit as st
from components.support import announcements, tickets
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


overview, directory, requests, history, support, news, plans = st.tabs(
    ["Overview", "Users", "Team Plan Inquiries", "Activity history",
     "Support tickets", "Announcements", "Plans"]
)
with overview:
    days = st.selectbox("Reporting period", [1, 7, 30, 90, "Custom"], index=2,
                        format_func=lambda value: {1: "Today", "Custom": "Custom"}.get(value, f"Last {value} days"))
    dates = {"days": days}
    if days == "Custom":
        left, right = st.columns(2)
        start = left.date_input("Start date")
        end = right.date_input("End date", min_value=start)
        dates = {"start": start.isoformat(), "end": end.isoformat()}
    data = api_optional("GET", "admin/overview?" + urlencode(dates))
    if data is None:
        data = api("GET", "admin")
    numbers = [
        ("Registered users", "users"), ("Active users", "active"),
        ("New registrations", "new_users"), ("Open plan inquiries", "open_inquiries"),
        ("Free", "free"), ("Pro", "pro"), ("Business", "business"),
        ("Open support tickets", "open_tickets")
    ]
    visible = [(title, data[key]) for title, key in numbers if key in data]
    for offset in range(0, len(visible), 4):
        group = visible[offset:offset + 4]
        for column, (title, value) in zip(st.columns(len(group)), group):
            column.metric(title, value)
    if data.get("growth"):
        st.subheader("New registrations")
        st.line_chart(data["growth"], x="date", y="count")
    if all(plan in data for plan in ("free", "pro", "business")):
        st.subheader("Plan distribution")
        st.bar_chart([{"Plan": plan.title(), "Users": data[plan]}
                      for plan in ("free", "pro", "business")], x="Plan", y="Users")
    if data.get("recent"):
        st.subheader("Latest registrations")
        for row in data["recent"]:
            st.text(f"{row['name']} · {row['created_at']}")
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
                c1.metric("DAU", str(analytics.get("active_users", {}).get("dau", analytics.get("dau", 0))))
                c2.metric("MAU", str(analytics.get("active_users", {}).get("mau", analytics.get("mau", 0))))
                conv = analytics.get("conversions") or analytics.get("conversion") or {}
                c3.metric("Simulated", str(conv.get("simulated", analytics.get("simulated_users", 0))))
                c4.metric(
                    "Complimentary / Paid",
                    f"{conv.get('complimentary', analytics.get('complimentary_users', 0))} / "
                    f"{conv.get('paid', analytics.get('paid_users', 0))}",
                )

                if retention := analytics.get("retention"):
                    st.caption(f"{retention['returning']} of {retention['eligible']} accounts older than 30 days were active in the last 30 days.")
                features = analytics.get("features") or {}
                if features:
                    st.subheader("Feature use")
                    summary = [{"Feature": k.replace("_", " ").title(), "Count": v} for k,v in features.items()]
                    st.bar_chart(summary, x="Feature", y="Count")
                    st.download_button("Export feature counts", _rows_to_csv(summary), "feature-counts.csv", "text/csv")

with directory:
    st.subheader("User directory")
    with st.form("admin_user_search"):
        query = st.text_input("Search by name or email", max_chars=320, key="admin_user_query_input")
        fields = st.columns(4)
        plan = fields[0].selectbox("Plan", ["Any", "Free", "Pro", "Business"])
        status = fields[1].selectbox("Status", ["Any", "Active", "Suspended"])
        verified = fields[2].selectbox("Email", ["Any", "Verified", "Unverified"])
        sort = fields[3].selectbox("Sort", ["Newest", "Oldest", "Name", "Last active"])
        left, right = st.columns(2)
        registered_from = left.date_input("Registered from", value=None)
        registered_to = right.date_input("Registered to", value=None)
        search = st.form_submit_button("Search users")
    if search:
        filters = {"sort": sort.lower().replace(" ", "_")}
        if plan != "Any":
            filters["plan"] = plan
        if status != "Any":
            filters["status"] = status.lower()
        if verified != "Any":
            filters["verified"] = str(verified == "Verified").lower()
        if registered_from:
            filters["registered_from"] = registered_from.isoformat()
        if registered_to:
            filters["registered_to"] = registered_to.isoformat()
        st.session_state.admin_filters = filters
        st.session_state.admin_user_query = query.strip()
        st.session_state.admin_user_offset = 0
        st.session_state.pop("admin_pro_pending", None)
        st.rerun()

    user_offset = st.session_state.get("admin_user_offset", 0)
    user_query = st.session_state.get("admin_user_query", "")
    params = {"details": "true", "offset": user_offset, "q": user_query}
    params.update(st.session_state.get("admin_filters", {}))
    users = api("GET", "admin/users?" + urlencode(params))
    pending = st.session_state.get("admin_pro_pending")
    if notice := st.session_state.pop("admin_action_notice", None):
        st.success(notice)
    if pending:
        endpoint = pending["endpoint"]
        action = pending["label"]
        st.warning(f"{action} for this user?")
        st.text(_display_email(pending["email"]))
        payload = dict(pending["payload"])
        if endpoint == "pro-temp":
            payload["days"] = st.number_input("Days of temporary Pro", min_value=1, max_value=365, value=30)
        post = endpoint in {"password-reset", "revoke-sessions"}
        if not post:
            reason = st.text_input("Reason (optional, saved to audit log)", max_chars=240, key="admin_pro_reason")
            if reason.strip():
                payload["reason"] = reason.strip()
        change = "Pro change" if endpoint == "pro" else "account action"
        if st.button("Confirm " + change):
            path = "admin/users/" + quote(pending["id"], safe="") + "/" + endpoint
            result = api("POST", path) if post else api("PATCH", path, json=payload)
            if result.get("ok") is True:
                st.session_state.pop("admin_pro_pending", None)
                st.session_state.pop("admin_pro_reason", None)
                st.session_state.admin_action_notice = (
                    "Password reset requested." if endpoint == "password-reset" else "Account updated."
                )
                st.rerun()
            st.error("The action could not be completed. Please retry.")
        if st.button("Cancel " + change):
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
            if "created_at" in user:
                st.caption("Suspended" if user.get("suspended") else "Active")
                st.text(f"Registered {user['created_at']} · Last active {user.get('last_active_at') or '—'}")
                st.text(f"PDFs {user['documents']} · Questions {user['questions']} · "
                        f"Storage {user['storage_bytes'] / 1024**2:.1f} MB")
                if user.get("period_end"):
                    st.caption(f"Access expires {user['period_end']}")
            uid = str(user["id"])
            if user.get("role") == "admin" or uid == str(st.session_state.me.get("id")):
                continue
            suspended = bool(user.get("suspended"))
            actions = [
                ("Reactivate" if suspended else "Suspend", "status", {"suspended": not suspended}),
                ("Revoke all sessions", "revoke-sessions", {}),
                ("Request password reset", "password-reset", {}),
            ]
            if user["complimentary"] or user["can_grant"]:
                label = "Revoke Pro" if user["complimentary"] else "Grant Pro"
                actions.insert(0, (label, "pro", {"enabled": not user["complimentary"]}))
            if user["can_grant"] and not suspended:
                actions.append(("Grant temporary Pro", "pro-temp", {}))
            with st.container(horizontal=True):
                for label, endpoint, body in actions:
                    if st.button(label, key=f"admin_{endpoint}_{uid}", disabled=bool(pending)):
                        st.session_state.admin_pro_pending = {
                            "id": uid, "email": user["email"], "label": label,
                            "endpoint": endpoint, "payload": body,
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

with requests:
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

with history:
    st.subheader("Admin audit log")
    with st.form("activity_filters"):
        search = st.text_input("Search by action, email or ID", max_chars=200)
        left, right = st.columns(2)
        after = left.date_input("From (UTC)", value=None)
        before = right.date_input("Through (UTC)", value=None)
        if st.form_submit_button("Filter activity"):
            if after and before and before < after:
                st.error("Choose an end date on or after the start date.")
            else:
                st.session_state.audit_filters = {k:v for k,v in
                    {"q":search.strip(),"start":after,"end":before}.items() if v}
                st.session_state.audit_offset = 0
    audit_offset = st.session_state.get("audit_offset", 0)
    audit_data = api("GET", "admin/audit?" + urlencode({"offset":audit_offset, **st.session_state.get("audit_filters", {})}))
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
            else (entry.get("target") or details.get("target_user_id") or "—")
        )
        audit_rows.append(
            {
                "created_at": entry.get("created_at", ""),
                "action": label,
                "actor": actor_display,
                "target": target_display,
                "result": entry.get("result", "Completed"),
            }
        )
        with st.container(border=True):
            st.caption(f"{label} · {entry['created_at']}")
            st.text(f"Actor: {actor_display}")
            st.text(f"Target: {target_display}")
            st.text(entry.get("result", "Completed"))
            if details.get("reason") and not mask_emails:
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

with support:
    with st.expander("Support Tickets"):
        if not st.session_state.get("admin_tickets_open"):
            if st.button("Load support tickets", key="admin_tickets_open_btn"):
                st.session_state.admin_tickets_open = True
                st.rerun()
        else:
            tickets(_display_email)

with news:
    if st.button("Manage announcements",key="manage_news_btn"):
        st.session_state["manage_news"]=True
    if st.session_state.get("manage_news"):
        announcements()
    with st.expander("Site-wide banner"):
        if not st.session_state.get("admin_platform_open"):
            if st.button("View announcement", key="admin_platform_open_btn"):
                st.session_state.admin_platform_open = True
                st.rerun()
        else:
            psettings = api_optional("GET", "admin/platform/settings", default=None)
            if psettings is None:
                st.info("Announcements are not available yet.")
            else:
                with st.form("admin_platform_settings_form"):
                    announcement = st.text_area(
                        "Platform announcement",
                        value=str(psettings.get("announcement") or ""),
                        max_chars=500,
                        key="admin_platform_announcement",
                    )
                    if st.form_submit_button("Save announcement"):
                        ok, _, err = api_try(
                            "PATCH",
                            "admin/platform/settings",
                            json={
                                "announcement": announcement.strip(),
                            },
                        )
                        if ok:
                            st.success("Announcement saved.")
                            st.rerun()
                        else:
                            st.warning(err or "Could not save announcement.")

with plans:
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

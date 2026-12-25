from urllib.parse import quote, urlencode

import streamlit as st
from utils.api_client import api

st.title("Service overview")
data = api("GET", "admin")
hidden_metrics = {"global_monthly_usd", "global_monthly_tokens"}
visible_items = [(k, v) for k, v in data.items() if k not in hidden_metrics]
for i, (label, value) in enumerate(visible_items):
    if i % 3 == 0:
        cols = st.columns(3)
    cols[i % 3].metric(
        label.replace("_", " ").title(),
        f"${value:.4f}"
        if label in ("monthly_estimated_usd", "estimated_usd")
        else f"{value:,}"
        if isinstance(value, int)
        else value,
    )

budget_usd = float(data.get("global_monthly_usd") or 0)
used_usd = float(data.get("monthly_estimated_usd") or 0)
if budget_usd > 0:
    ratio = min(1.0, used_usd / budget_usd)
    st.progress(ratio, text=f"Global monthly AI budget: ${used_usd:.4f} / ${budget_usd:.2f}")

with st.expander("System health & database runtime role"):
    health = api("GET", "admin/health")
    role = health.get("runtime_role", {})
    st.write(f"Status: **{health.get('status', 'unknown')}** · Role: `{role.get('role', '—')}`")
    st.caption(
        f"Superuser: {role.get('superuser')} · BYPASSRLS: {role.get('bypassrls')} · "
        f"Owned tenant tables: {len(role.get('owned_tenant_tables') or [])}"
    )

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
    st.text(pending["email"])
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
        st.text(user["email"])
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

st.subheader("Account costs this month")
st.caption(
    "Estimated USD from token ceilings, including unsettled requests. Local inference records zero provider cost."
)
offset = st.session_state.get("cost_offset", 0)
costs = api("GET", f"admin/costs?offset={offset}")
st.dataframe(costs["items"])
if offset and st.button("Previous"):
    st.session_state.cost_offset = offset - 50
    st.rerun()
if costs["more"] and st.button("Next"):
    st.session_state.cost_offset = offset + 50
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
            st.text(f"Reply email: {item['email']}")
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
for entry in audit_data["items"]:
    details = entry.get("details") or {}
    label = "Granted Pro" if entry["action"] == "pro.grant" else "Revoked Pro" if entry["action"] == "pro.revoke" else entry["action"]
    with st.container(border=True):
        st.caption(f"{label} · {entry['created_at']}")
        st.text(f"Actor: {entry.get('actor_email') or '—'}")
        st.text(f"Target: {details.get('target_email') or details.get('target_user_id') or '—'}")
        if details.get("reason"):
            st.text(f"Reason: {details['reason']}")
if audit_offset and st.button("Previous audit entries"):
    st.session_state.audit_offset = max(0, audit_offset - 20)
    st.rerun()
if audit_data["more"] and st.button("Next audit entries"):
    st.session_state.audit_offset = audit_offset + 20
    st.rerun()

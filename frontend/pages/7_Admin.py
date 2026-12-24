from urllib.parse import quote, urlencode

import streamlit as st
from utils.api_client import api

st.title("Service overview")
data = api("GET", "admin")
for i, (label, value) in enumerate(data.items()):
    if i % 3 == 0:
        cols = st.columns(3)
    cols[i % 3].metric(
        label.replace("_", " ").title(),
        f"${value:.4f}" if label == "monthly_estimated_usd" else value,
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
    if st.button("Confirm Pro change"):
        result = api("PATCH", "admin/users/" + quote(pending["id"], safe="") + "/pro",
                     json={"enabled": pending["enabled"]})
        if result.get("ok") is True:
            st.session_state.pop("admin_pro_pending", None)
            st.rerun()
        st.error("The Pro access change could not be saved. Please retry.")
    if st.button("Cancel Pro change"):
        st.session_state.pop("admin_pro_pending", None)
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

st.subheader("Team Plan Inquiries")
if not st.session_state.get("admin_inbox_open"):
    if st.button("Open inquiry inbox"):
        st.session_state.admin_inbox_open = True
        st.rerun()
else:
    if st.button("Close inquiry inbox"):
        st.session_state.pop("admin_inbox_open", None)
        st.session_state.pop("inquiry_offset", None)
        st.rerun()
    inquiry_offset = st.session_state.get("inquiry_offset", 0)
    inbox = api("GET", f"admin/inquiries?offset={inquiry_offset}")
    if not inbox["items"]:
        st.caption("No inquiries on this page.")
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

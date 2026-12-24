from urllib.parse import quote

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

st.subheader("Private team inquiries")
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

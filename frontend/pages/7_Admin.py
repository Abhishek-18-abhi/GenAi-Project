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

import streamlit as st
from utils.api_client import api

st.title("Service overview")
data = api("GET", "admin")
for i, (label, value) in enumerate(data.items()):
    if i % 3 == 0:
        cols = st.columns(3)
    cols[i % 3].metric(
        label.replace("_", " ").title(),
        f"${value:.4f}" if label == "estimated_usd" else value,
    )

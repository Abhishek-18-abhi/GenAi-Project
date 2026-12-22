import streamlit as st
from utils.api_client import api, upload_pdf

st.title("Upload a PDF")
plan = api("GET", "usage")["usage"]
st.caption(
    f"{plan['name']} plan · Up to {plan['max_mb']} MB and {plan['max_pages']} pages per document"
)
file = st.file_uploader("Choose a PDF with text or an English scan", type=["pdf"])
if st.button("Add to library", type="primary", disabled=file is None):
    if file.size > plan["max_mb"] * 1024**2:
        st.error("This PDF exceeds your plan's size limit.")
        st.stop()
    upload_pdf(file.name, file.getvalue())
    st.switch_page("pages/2_Dashboard.py")

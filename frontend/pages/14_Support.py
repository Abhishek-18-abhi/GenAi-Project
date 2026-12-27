"""Private Help & Support inbox."""

import streamlit as st
from components.support import tickets
from utils.api_client import api_try

st.title("Help & Support")
with st.form("new_ticket"):
    category = st.selectbox(
        "Category",
        [
            "Account and login",
            "PDF upload",
            "AI answers",
            "Subscription",
            "Technical issue",
            "Feature request",
            "Other",
        ],
    )
    subject = st.text_input("Subject", max_chars=200)
    message = st.text_area("Describe the problem", max_chars=4000)
    st.caption("Support staff will read this message. Do not paste private document text. Leave out passwords and payment details.")
    if st.form_submit_button("Submit ticket"):
        ok, _, error = api_try(
            "POST",
            "tickets",
            json={"category": category, "subject": subject, "message": message},
        )
        if ok:
            st.success("Ticket submitted.")
            st.session_state["tickets_offset"] = 0
        else:
            st.warning(error or "Could not submit your ticket.")
st.subheader("My tickets")
tickets()

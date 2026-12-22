import streamlit as st
from utils.api_client import api, signout

st.title("Profile")
for field in ("name", "email", "role"):
    st.caption(field.title())
    st.text(st.session_state.me[field])
if st.button("Sign out of this session"):
    signout()

with st.expander("Delete my account and all data"):
    st.warning(
        "Permanently remove your login, PDFs, vectors, chats, workspaces, API keys, usage and receipts. Cancel recurring billing or checkout first and save receipts. Remaining access ends immediately."
    )
    st.caption(
        "If you signed up with Google and have no password, use the web demo to confirm your identity."
    )
    with st.form("erase", clear_on_submit=True):
        password = st.text_input("Current password", type="password")
        confirmation = st.text_input("Type DELETE to confirm")
        if st.form_submit_button("Permanently delete account"):
            api(
                "POST",
                "auth/delete-account",
                json={"password": password, "confirmation": confirmation},
            )
            st.session_state.clear()
            st.rerun()

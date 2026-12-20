import streamlit as st
from utils.api_client import signout

st.title("Profile")
for field in ("name", "email", "role"):
    st.caption(field.title())
    st.text(st.session_state.me[field])
if st.button("Sign out of this session"):
    signout()

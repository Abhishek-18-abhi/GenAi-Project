import streamlit as st
from utils.api_client import api

left, right = st.columns([1.2, 1], gap="large", vertical_alignment="center")
with left:
    st.markdown(
        """<div class="hero"><small>DOCUMIND &nbsp; / &nbsp; AI READER</small>
    <strong>Ask a question.<br>Find the page.</strong>
    <p>Explore your PDFs, compare sources and take a summary with you. Follow each answer back to the text.</p></div>""",
        unsafe_allow_html=True,
    )
with right:
    st.header("Your workspace")
    st.caption(
        "Use your email and password here. Google sign-in is available in the web demo."
    )
    mode = st.segmented_control(
        "Account",
        ["Sign in", "Create account"],
        default="Sign in",
        label_visibility="collapsed",
    )
    signup = mode == "Create account"
    with st.form("login", border=False):
        data = {}
        if signup:
            data["name"] = st.text_input("Full name", max_chars=80).strip()
        data["email"] = st.text_input("Email", placeholder="you@example.com")
        data["password"] = st.text_input(
            "Password", type="password", placeholder="At least 8 characters"
        )
        if st.form_submit_button(
            "Create account" if signup else "Sign in", type="primary", width="stretch"
        ):
            if signup and not data["name"]:
                st.warning("Enter your name.")
                st.stop()
            if "@" not in data["email"]:
                st.warning("Enter a valid email address.")
                st.stop()
            if len(data["password"]) < 8:
                st.warning("Your password needs at least 8 characters.")
                st.stop()
            with st.spinner("Creating account…" if signup else "Signing in…"):
                result = api(
                    "POST", "auth/signup" if signup else "auth/login", json=data
                )
            if result.get("verification_required"):
                st.session_state.pending_email = data["email"]
                api("POST", "auth/send-code", json={"email": data["email"]})
            else:
                st.session_state.tokens = result
            st.rerun()
    with st.expander("Verify an existing email"):
        with st.form("resend"):
            address = st.text_input("Account email").strip()
            if st.form_submit_button("Send a verification code"):
                if "@" not in address:
                    st.warning("Enter your account email.")
                else:
                    api("POST", "auth/send-code", json={"email": address})
                    st.session_state.pending_email = address
    if email := st.session_state.get("pending_email"):
        with st.form("verify"):
            otp = st.text_input("Verification code sent to " + email)
            if st.form_submit_button("Verify email"):
                api(
                    "POST",
                    "auth/verify-email",
                    json={"email": email, "otp": otp.strip()},
                )
                del st.session_state.pending_email
                st.success("Email verified. You can sign in now.")

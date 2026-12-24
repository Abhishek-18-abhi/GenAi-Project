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
    if st.session_state.pop("password_reset_notice", False):
        st.success("Password reset. Sign in with your new password.")
    st.caption(
        "Use your email and password here. Google sign-in is available in the web demo."
    )
    if st.session_state.get("reset_open"):
        email = st.session_state.get("reset_email", "")
        st.subheader("Choose a new password" if email else "Reset your password")
        if email:
            st.info("If an account can be reset for this email, we’ll send a code. Check your inbox and spam folder.")
            with st.form("reset_password", clear_on_submit=False):
                otp = st.text_input("Reset code", max_chars=12)
                password = st.text_input("New password", type="password", max_chars=128)
                submit = st.form_submit_button("Reset password", type="primary")
            if submit:
                if not 4 <= len(otp.strip()) <= 12 or not 8 <= len(password) <= 128:
                    st.warning("Enter a 4–12 character code and an 8–128 character password.")
                else:
                    result = api("POST", "auth/reset-password", json={
                        "email": email, "otp": otp.strip(), "password": password,
                    })
                    if result.get("ok") is True:
                        st.session_state.pop("reset_open", None)
                        st.session_state.pop("reset_email", None)
                        st.session_state.password_reset_notice = True
                        st.rerun()
                    st.error("Password reset failed. Please retry.")
            if st.button("Resend code"):
                api("POST", "auth/forgot-password", json={"email": email})
                st.info("If an account can be reset for this email, we’ll send a code.")
            if st.button("Change email"):
                st.session_state.pop("reset_email", None)
                st.rerun()
        else:
            with st.form("request_reset"):
                address = st.text_input("Account email", placeholder="you@example.com").strip()
                submit = st.form_submit_button("Send reset code", type="primary")
            if submit:
                if "@" not in address:
                    st.warning("Enter a valid email address.")
                else:
                    api("POST", "auth/forgot-password", json={"email": address})
                    st.session_state.reset_email = address
                    st.rerun()
        if st.button("Back to sign in"):
            st.session_state.pop("reset_open", None)
            st.session_state.pop("reset_email", None)
            st.rerun()
        st.stop()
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
            "Password", type="password", max_chars=128, placeholder="At least 8 characters"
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
    if not signup and st.button("Forgot password?"):
        st.session_state.reset_open = True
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

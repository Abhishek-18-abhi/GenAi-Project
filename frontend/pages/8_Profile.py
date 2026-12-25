import streamlit as st
from utils.api_client import api, api_try, signout

LANGUAGES = [
    "English",
    "Hindi",
    "Gujarati",
    "Marathi",
    "Spanish",
    "French",
    "German",
    "Tamil",
    "Bengali",
    "Telugu",
    "Kannada",
    "Portuguese",
]
MAX_AVATAR_BYTES = 100 * 1024

st.title("Profile")
me = st.session_state.get("me") or api("GET", "auth/me")
st.session_state.me = me

avatar = me.get("avatar_url") or me.get("avatar")
if avatar:
    st.image(avatar, width=96)

for field in ("name", "email", "role"):
    st.caption(field.title())
    st.text(me[field])

with st.expander("Profile photo"):
    avatar_file = st.file_uploader(
        "Upload PNG, JPEG, or WEBP (max 100 KB)",
        type=["png", "jpg", "jpeg", "webp"],
        key="profile_avatar_upload",
    )
    a1, a2 = st.columns(2)
    if a1.button("Upload photo", disabled=avatar_file is None, key="upload_avatar_btn"):
        if avatar_file.size > MAX_AVATAR_BYTES:
            st.error("Profile photo must be 100 KB or smaller.")
        else:
            ok, payload, err = api_try(
                "POST",
                "profile/avatar",
                files={
                    "file": (
                        avatar_file.name,
                        avatar_file.getvalue(),
                        avatar_file.type or "image/png",
                    )
                },
            )
            if ok:
                if isinstance(payload, dict):
                    me = {**me, **payload}
                    st.session_state.me = me
                st.success("Profile photo updated.")
                st.rerun()
            else:
                st.error(err or "Could not upload profile photo.")
    if a2.button("Remove photo", disabled=not avatar, key="remove_avatar_btn"):
        ok, _, err = api_try("DELETE", "profile/avatar")
        if ok:
            me = {k: v for k, v in me.items() if k not in {"avatar", "avatar_url"}}
            st.session_state.me = me
            st.success("Profile photo removed.")
            st.rerun()
        else:
            st.error(err or "Could not remove profile photo.")

prefs = me.get("preferences") or {}
current_lang = prefs.get("language", "English")
lang_index = LANGUAGES.index(current_lang) if current_lang in LANGUAGES else 0

with st.expander("Edit profile & preferences", expanded=True):
    with st.form("profile_settings"):
        new_name = st.text_input(
            "Display name", value=me.get("name", ""), max_chars=80
        ).strip()
        default_lang = st.selectbox(
            "Default answer language", LANGUAGES, index=lang_index
        )
        beginner_default = st.toggle(
            "Explain like I’m a beginner by default",
            value=bool(prefs.get("beginner", False)),
        )
        if st.form_submit_button("Save profile", type="primary"):
            if not new_name:
                st.warning("Display name cannot be empty.")
            else:
                new_prefs = {
                    **prefs,
                    "language": default_lang,
                    "beginner": beginner_default,
                }
                ok, payload, err = api_try(
                    "PATCH",
                    "profile",
                    json={"name": new_name, "preferences": new_prefs},
                )
                if ok:
                    updated = {**me, "name": new_name, "preferences": new_prefs}
                    if isinstance(payload, dict):
                        updated.update(payload)
                    st.session_state.me = updated
                    st.success("Profile updated.")
                else:
                    st.error(err or "Could not update profile.")

if st.button("Sign out of this session"):
    signout()

with st.expander("Delete my account and all data"):
    st.warning(
        "Permanently remove your login, PDFs, vectors, chats, workspaces, usage and receipts. Cancel recurring billing or checkout first and save receipts. Remaining access ends immediately."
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

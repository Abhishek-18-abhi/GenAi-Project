import json
from urllib.parse import quote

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


def _safe_text(value: object, fallback: str = "—", max_len: int = 160) -> str:
    if value is None:
        return fallback
    text = str(value).replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return fallback
    return text[:max_len]


def _extract_items(payload: object, *keys: str) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in keys:
            val = payload.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


st.subheader("Security & Privacy")

with st.expander("Active sessions & devices", expanded=False):
    st.caption("Review devices currently signed in to your account and revoke access if needed.")
    if st.button("Load active sessions", key="profile_load_sessions_btn"):
        ok, payload, err = api_try("GET", "auth/sessions")
        if ok:
            st.session_state["profile_sessions"] = _extract_items(payload, "items", "sessions")
            st.session_state["profile_sessions_error"] = None
        else:
            st.session_state["profile_sessions"] = None
            st.session_state["profile_sessions_error"] = err or "Could not load active sessions."

    sessions_err = st.session_state.get("profile_sessions_error")
    if sessions_err:
        st.error(sessions_err)

    sessions = st.session_state.get("profile_sessions")
    if isinstance(sessions, list):
        if not sessions:
            st.info("No active sessions found.")
        for idx, sess in enumerate(sessions):
            sid = sess.get("id") or sess.get("sid") or sess.get("session_id")
            label = _safe_text(
                sess.get("label") or sess.get("device") or sess.get("user_agent"),
                fallback="Unknown device",
            )
            ip_hint = _safe_text(sess.get("ip_hint") or sess.get("ip"))
            last_used = _safe_text(
                sess.get("last_used_at")
                or sess.get("last_used")
                or sess.get("updated_at")
                or sess.get("created_at")
            )
            is_current = bool(sess.get("is_current") or sess.get("current"))
            with st.container(border=True):
                c1, c2 = st.columns([3, 1])
                c1.text(f"{label} [Current]" if is_current else label)
                c1.caption(f"IP: {ip_hint} · Last used: {last_used}")
                if c2.button(
                    "Revoke",
                    key=f"profile_revoke_session_{sid or idx}",
                    disabled=is_current or not sid,
                ):
                    ok, _, err = api_try("DELETE", f"auth/sessions/{quote(str(sid), safe='')}")
                    if ok:
                        st.session_state["profile_sessions"] = [
                            s for s in sessions if (s.get("id") or s.get("sid") or s.get("session_id")) != sid
                        ]
                        st.success("Session revoked.")
                        st.rerun()
                    else:
                        st.error(err or "Could not revoke session.")

        if st.button("Sign out all devices", key="profile_revoke_all_sessions_btn"):
            ok, _, err = api_try("POST", "auth/sessions/revoke-all")
            if ok:
                st.session_state.clear()
                st.rerun()
            else:
                st.error(err or "Could not sign out all devices.")

with st.expander("Security activity log", expanded=False):
    st.caption("Recent sign-ins, session revocations, and account security events (masked/safe fields only).")
    if st.button("Load security activity", key="profile_load_security_events_btn"):
        ok, payload, err = api_try("GET", "auth/security-events")
        if ok:
            st.session_state["profile_security_events"] = _extract_items(payload, "items", "events")
            st.session_state["profile_security_events_error"] = None
        else:
            st.session_state["profile_security_events"] = None
            st.session_state["profile_security_events_error"] = (
                err or "Could not load security activity log."
            )

    events_err = st.session_state.get("profile_security_events_error")
    if events_err:
        st.error(events_err)

    events = st.session_state.get("profile_security_events")
    if isinstance(events, list):
        if not events:
            st.info("No recent security events recorded.")
        for event in events:
            action = _safe_text(
                event.get("event") or event.get("action") or event.get("type"),
                fallback="Security event",
            )
            when = _safe_text(event.get("created_at") or event.get("timestamp"))
            summary = _safe_text(event.get("summary") or event.get("detail"), fallback="")
            ip_hint = _safe_text(event.get("ip_hint") or event.get("ip"), fallback="")
            meta = f"When: {when}"
            if ip_hint:
                meta += f" · IP: {ip_hint}"
            with st.container(border=True):
                st.text(action)
                if summary:
                    st.text(summary)
                st.caption(meta)

with st.expander("Two-factor authentication (MFA) status", expanded=False):
    st.caption("Check whether multi-factor authentication is managed by your sign-in provider.")
    if st.button("Check MFA status", key="profile_load_mfa_status_btn"):
        ok, payload, err = api_try("GET", "auth/security-status")
        if ok and isinstance(payload, dict):
            st.session_state["profile_mfa_status"] = payload
            st.session_state["profile_mfa_status_error"] = None
        else:
            st.session_state["profile_mfa_status"] = None
            st.session_state["profile_mfa_status_error"] = err or "Could not check MFA status."

    mfa_err = st.session_state.get("profile_mfa_status_error")
    if mfa_err:
        st.error(mfa_err)

    mfa_status = st.session_state.get("profile_mfa_status")
    if isinstance(mfa_status, dict):
        enabled = bool(mfa_status.get("mfa_enabled"))
        managed = bool(mfa_status.get("mfa_managed") or mfa_status.get("managed_by_provider"))
        provider = _safe_text(mfa_status.get("provider") or mfa_status.get("auth_provider"), fallback="identity provider")
        guidance = _safe_text(
            mfa_status.get("mfa_guidance")
            or mfa_status.get("guidance")
            or mfa_status.get("message"),
            fallback="",
            max_len=320,
        )
        if enabled:
            st.success(f"Two-factor authentication is enabled ({provider}).")
        elif managed:
            st.info(
                f"MFA is managed externally through {provider}. "
                "Enable or update two-factor settings directly in your provider account."
            )
        else:
            st.warning(
                "Two-factor authentication is not currently enabled on this account. "
                "If your deployment uses a managed identity provider, configure MFA there."
            )
        if guidance:
            st.caption(guidance)

with st.expander("Export My Data (JSON)", expanded=False):
    st.caption("Request a portable JSON copy of your profile, documents metadata, study items, and settings.")
    if st.button("Prepare data export", key="profile_export_data_btn"):
        ok, payload, err = api_try("GET", "account/export")
        if ok:
            st.session_state["profile_export_json"] = json.dumps(payload, indent=2, ensure_ascii=False)
            st.session_state["profile_export_error"] = None
            st.success("Your data export is ready to download.")
        else:
            st.session_state["profile_export_json"] = None
            st.session_state["profile_export_error"] = err or "Could not export account data."

    export_err = st.session_state.get("profile_export_error")
    if export_err:
        st.error(export_err)

    export_json = st.session_state.get("profile_export_json")
    if isinstance(export_json, str):
        st.download_button(
            "Download data export (JSON)",
            data=export_json,
            file_name="documind-data-export.json",
            mime="application/json",
            key="profile_export_download_btn",
        )

# Read the same authoritative preferences as the web client before editing.
if "profile_privacy_defaults" not in st.session_state:
    ok, payload, err = api_try("GET", "auth/security-status")
    if ok and isinstance(payload, dict) and "privacy_prefs" in payload:
        st.session_state.profile_privacy_defaults = {
            **(payload["privacy_prefs"] or {}),
            "retention_days": payload.get("retention_days") or 0,
        }
privacy_defaults = st.session_state.get("profile_privacy_defaults", {})
raw_retention = privacy_defaults.get("retention_days", 0)
try:
    default_retention = max(0, min(3650, int(raw_retention)))
except (TypeError, ValueError):
    default_retention = 0

with st.expander("Document retention & privacy preferences", expanded=False):
    st.caption(
        "When you open your library, ready or failed files move to Trash after the selected "
        "number of days since upload, last opening or restoration, whichever is most recent. "
        "Permanent deletion is manual. Enter 0 to turn retention off."
    )
    if not privacy_defaults:
        st.warning("Could not load privacy preferences. Reload before saving changes.")
    with st.form("profile_privacy_settings"):
        retention_days = int(
            st.number_input(
                "Document retention days (0 = keep indefinitely, or 7–3650)",
                min_value=0,
                max_value=3650,
                value=default_retention,
                step=1,
                key="profile_retention_days",
            )
        )
        essential_only = st.toggle(
            "Essential only",
            value=bool(privacy_defaults.get("essential_only", True)),
            key="profile_essential_only",
        )
        analytics_opt_in = st.toggle(
            "Allow optional analytics",
            value=bool(privacy_defaults.get("analytics_opt_in", False)),
            key="profile_analytics_opt_in",
        )
        product_emails = st.toggle(
            "Product update emails",
            value=bool(privacy_defaults.get("product_emails", False)),
            key="profile_product_emails",
        )
        if st.form_submit_button("Save privacy preferences", disabled=not privacy_defaults):
            if retention_days != 0 and retention_days < 7:
                st.warning("Retention days must be 0 (keep indefinitely) or between 7 and 3650.")
            else:
                privacy_payload = {
                    "retention_days": retention_days,
                    "privacy_prefs": {
                        "essential_only": bool(essential_only),
                        "analytics_opt_in": bool(analytics_opt_in),
                        "product_emails": bool(product_emails),
                    },
                }
                ok, payload, err = api_try("PATCH", "account/privacy", json=privacy_payload)
                if ok:
                    saved_privacy = {
                        **payload["privacy_prefs"],
                        "retention_days": payload["retention_days"],
                    }
                    st.session_state.profile_privacy_defaults = saved_privacy
                    st.session_state.me = {**me, "privacy": saved_privacy}
                    st.success("Privacy preferences saved.")
                else:
                    st.error(err or "Could not update privacy preferences.")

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

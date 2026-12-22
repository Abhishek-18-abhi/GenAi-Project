"""Server-to-server requests with one retry after access expiry."""

import os

import requests
import streamlit as st

base = os.getenv("API_URL", "http://127.0.0.1:8012").rstrip("/") + "/api/v1/"


def api(method: str, path: str, stream: bool = False, **kwargs):
    try:
        for attempt in range(2):
            pair = st.session_state.get("tokens")
            headers = (
                {"Authorization": "Bearer " + pair["access_token"]} if pair else {}
            )
            result = requests.request(
                method,
                base + path,
                headers=headers,
                timeout=(12, 900),
                stream=stream,
                **kwargs,
            )
            if result.status_code != 401 or not pair:
                break
            result.close()
            refresh = requests.post(
                base + "auth/refresh",
                json={"refresh_token": pair["refresh_token"]},
                timeout=30,
            )
            if not refresh.ok or attempt:
                st.session_state.clear()
                st.rerun()
            st.session_state.tokens = refresh.json()
        if not result.ok:
            st.error(result.json()["detail"])
            if result.status_code in (402, 429) and pair:
                st.page_link(
                    "pages/6_Billing.py", label="View limits and upgrade options"
                )
            st.stop()
        return result if stream else result.json()
    except requests.RequestException:
        st.error("The API is unavailable. Check your connection and retry.")
        st.stop()


def signout() -> None:
    api("POST", "auth/logout")
    st.session_state.clear()
    st.rerun()


def select_document(all_docs: bool = False) -> str | None:
    options = {
        d["id"]: d["filename"]
        for d in api("GET", "documents")
        if d["status"] == "ready"
    }
    if not options:
        st.info("Upload a PDF and wait until indexing finishes.")
        st.page_link("pages/3_Upload.py", label="Upload a PDF")
        st.stop()
    if all_docs:
        options = {None: "All documents", **options}
    preferred = st.session_state.pop("focus", None)
    return st.selectbox(
        "Source",
        options.keys(),
        index=list(options).index(preferred) if preferred in options else 0,
        format_func=options.get,
    )

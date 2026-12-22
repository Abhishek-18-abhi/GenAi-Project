"""Server-to-server requests with one retry after access expiry."""

import hashlib
import os

import requests
import streamlit as st

base = os.getenv("API_URL", "http://127.0.0.1:8012").rstrip("/") + "/api/v1/"


def api(method: str, path: str, stream: bool = False, **kwargs):
    extra = kwargs.pop("headers", {})
    try:
        for attempt in range(2):
            pair = st.session_state.get("tokens")
            headers = (
                {"Authorization": "Bearer " + pair["access_token"]} if pair else {}
            )
            result = requests.request(
                method,
                base + path,
                headers={**extra, **headers},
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
            try:
                detail = result.json().get("detail")
            except ValueError:
                detail = None
            st.error(
                detail
                if isinstance(detail, str)
                else f"Request failed (HTTP {result.status_code}). Please retry."
            )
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


def upload_pdf(name: str, data: bytes):
    """Use the same part sizes and content checksum as the browser."""
    if len(data) <= 3 * 1024**2:
        return api("POST", "documents", files={"file": (name, data, "application/pdf")})
    job = api(
        "POST",
        "documents/uploads",
        json={
            "name": name,
            "size": len(data),
            "checksum": hashlib.sha256(data).hexdigest(),
        },
    )
    path = "documents/uploads/" + job["id"]
    progress = st.progress(0, text="Preparing upload")
    done = False
    try:
        step = job["part_size"]
        for offset in range(0, len(data), step):
            part = api(
                "POST",
                f"{path}/{offset}",
                headers={"X-Upload-Ticket": job["ticket"]},
                data=data[offset : offset + step],
            )
            progress.progress(part["received"] / len(data), text="Uploading PDF")
        result = api("POST", path)
        done = True
        return result
    finally:
        if not done and st.session_state.get("tokens"):
            api("DELETE", path)

"""Server-to-server requests with one retry after access expiry."""

import hashlib
import os
from time import monotonic

import requests
import streamlit as st

base = os.getenv("API_URL", "http://127.0.0.1:8012").rstrip("/") + "/api/v1/"


def invalidate_library() -> None:
    st.session_state.pop("library_metadata", None)


def _send(method: str, path: str, stream: bool = False, **kwargs):
    extra = kwargs.pop("headers", {})
    timeout = kwargs.pop("timeout", (12, 900))
    for attempt in range(2):
        pair = st.session_state.get("tokens")
        headers = {"Authorization": "Bearer " + pair["access_token"]} if pair else {}
        result = requests.request(
            method,
            base + path,
            headers={**extra, **headers},
            timeout=timeout,
            stream=stream,
            **kwargs,
        )
        if result.status_code != 401 or not pair:
            return result, pair
        result.close()
        refresh = requests.post(
            base + "auth/refresh",
            json={"refresh_token": pair["refresh_token"]},
            timeout=30,
        )
        if not refresh.ok or attempt:
            st.session_state.clear()
            st.rerun()
        invalidate_library()
        st.session_state.tokens = refresh.json()
    return result, st.session_state.get("tokens")


def api(method: str, path: str, stream: bool = False, *, on_error=None, **kwargs):
    if method in {"POST", "PATCH", "DELETE"} and (
        path == "documents" or path.startswith("documents/")
    ):
        invalidate_library()
    try:
        result, pair = _send(method, path, stream=stream, **kwargs)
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
            if on_error:
                on_error()
            st.stop()
        return result if stream else result.json()
    except requests.RequestException:
        st.error("The API is unavailable. Check your connection and retry.")
        if on_error:
            on_error()
        st.stop()


def api_optional(method: str, path: str, default=None, *, binary=False, **kwargs):
    """Best-effort request that falls back to default when an endpoint is unavailable."""
    if method in {"POST", "PATCH", "DELETE"} and (
        path == "documents" or path.startswith("documents/")
    ):
        invalidate_library()
    try:
        result, _ = _send(method, path, **kwargs)
        if not result.ok:
            return default
        if binary:
            return result.content or default
        if not result.content:
            return {"ok": True} if default is None else default
        return result.json()
    except (requests.RequestException, ValueError):
        return default


def api_try(method: str, path: str, *, on_http_error=None, **kwargs) -> tuple[bool, object, str | None]:
    """Perform a request and return (ok, payload, error_message) without stopping."""
    if method in {"POST", "PATCH", "DELETE"} and (
        path == "documents" or path.startswith("documents/")
    ):
        invalidate_library()
    try:
        result, _ = _send(method, path, **kwargs)
        if not result.ok:
            try:
                detail = result.json().get("detail")
            except ValueError:
                detail = None
            message = (
                detail
                if isinstance(detail, str)
                else f"Request failed (HTTP {result.status_code}). Please retry."
            )
            if on_http_error:
                on_http_error(result.status_code)
            return False, None, message
        if not result.content:
            return True, {"ok": True}, None
        return True, result.json(), None
    except requests.RequestException:
        return False, None, "The API is unavailable. Check your connection and retry."
    except ValueError:
        return True, {"ok": True}, None


def library_documents(on_error) -> list[dict]:
    """Keep settled metadata briefly inside this signed-in Streamlit session."""
    token = st.session_state.get("tokens", {}).get("access_token")
    cached = st.session_state.get("library_metadata")
    if token and cached and cached[0] == token and cached[1] > monotonic():
        return cached[2]
    invalidate_library()
    with st.spinner("Loading documents…"):
        docs = api("GET", "documents", on_error=on_error)
    token = st.session_state.get("tokens", {}).get("access_token")
    if token and not any(d["status"] in {"pending", "processing"} for d in docs):
        st.session_state.library_metadata = (token, monotonic() + 10, docs)
    return docs


def signout() -> None:
    api("POST", "auth/logout")
    st.session_state.clear()
    st.rerun()


def select_document(all_docs: bool = False, *, documents=None) -> str | None:
    options = {
        d["id"]: d["filename"]
        for d in (documents if documents is not None else api("GET", "documents"))
        if d["status"] == "ready"
    }
    if not options:
        st.info("Upload a PDF and wait until indexing finishes.")
        st.page_link("pages/2_Dashboard.py", label="Go to Library to upload a PDF")
        st.stop()
    if all_docs:
        options = {None: "All documents", **options}
    preferred = st.session_state.pop("focus", None)
    # Keep a library shortcut selected when the reader or chat reruns the page.
    key = "chat_source" if all_docs else "document_source"
    if preferred is not None and preferred in options:
        st.session_state[key] = preferred
    elif st.session_state.get(key) not in options:
        st.session_state.pop(key, None)
    return st.selectbox(
        "Source",
        options.keys(),
        key=key,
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

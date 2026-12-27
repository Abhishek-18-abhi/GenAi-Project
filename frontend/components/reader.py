"""Read a single owner-scoped page without downloading the original file."""

from io import BytesIO

import streamlit as st
from PIL import Image
from utils.api_client import api_optional


def viewport(image, rotation, zoom, position):
    if rotation:
        image = image.rotate(-rotation, expand=True)
    width = max(1, image.width * 100 // zoom)
    left = (image.width - width) * position // 100
    return image.crop((left, 0, left + width, image.height))


@st.fragment
def show_reader(doc):
    did = doc["id"]
    count = max(1, doc.get("page_count") or 1)
    initial = min(count, max(1, doc.get("last_page") or 1))
    pdf = doc.get("source_format", "pdf") == "pdf"
    controls = st.columns(3) if pdf else [st]
    number = controls[0].number_input(
        f"Page of {count}", 1, count, initial, key=f"reader_page_{did}"
    )
    if pdf:
        zoom = controls[1].selectbox(
            "Zoom", [100, 125, 150, 200], format_func=lambda z: f"{z}%"
        )
        rotation = controls[2].selectbox(
            "Rotate", [0, 90, 180, 270], format_func=lambda r: f"{r}°"
        )
        position = st.slider("Pan horizontally", 0, 100, 50) if zoom > 100 else 0

    # Only one page per session. Avoid refetching on chat and zoom reruns.
    key = (st.session_state.get("me", {}).get("id"), did, number, pdf)
    cached = st.session_state.get("reader_page_cache")
    cache_hit = cached and cached[0] == key
    if cache_hit:
        content = cached[1]
    else:
        st.session_state.pop("reader_page_cache", None)
        if pdf:
            content = api_optional(
                "GET", f"documents/{did}/pages/{number}", binary=True
            )
        else:
            page = api_optional("GET", f"intelligence/pages/{did}/{number}", default={})
            content = page.get("content")
        if not content:
            st.warning("Page unavailable. You can still ask a question.")
            return

    with st.container(height=560):
        if not pdf:
            st.text(content)
        else:
            try:
                with Image.open(BytesIO(content), formats=["JPEG", "PNG"]) as image:
                    st.image(
                        viewport(image, rotation, zoom, position),
                        width="stretch",
                        alt=f"{doc['filename']}, page {number}",
                    )
            except (OSError, ValueError, Image.DecompressionBombError):
                st.session_state.pop("reader_page_cache", None)
                st.warning("The page image could not be displayed.")
                return

    if not cache_hit:
        st.session_state.reader_page_cache = (key, content)
        if not api_optional(
            "POST", f"documents/{did}/open", json={"last_page": number}
        ):
            st.caption("Could not save your reading position.")

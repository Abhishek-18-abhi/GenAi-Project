"""Download reports without rendering untrusted HTML."""

from html import escape

import pymupdf
import streamlit as st


def downloads(text: str, title: str) -> None:
    import io

    out = io.BytesIO()
    writer = pymupdf.Story(html="<p>" + escape(text).replace("\n", "<br>") + "</p>")
    sink = pymupdf.DocumentWriter(out)
    while True:
        device = sink.begin_page(pymupdf.Rect(0, 0, 595, 842))
        more, _ = writer.place(pymupdf.Rect(48, 48, 547, 794))
        writer.draw(device)
        sink.end_page()
        if not more:
            break
    sink.close()
    a, b = st.columns(2)
    a.download_button("Download PDF", out.getvalue(), title + ".pdf", "application/pdf")
    b.download_button("Download Markdown", text, title + ".md", "text/markdown")

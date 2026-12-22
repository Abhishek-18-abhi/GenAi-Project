from pathlib import Path

import streamlit as st

policy = (Path(__file__).resolve().parents[2] / "public" / "privacy.html").read_text(
    encoding="utf8"
)
st.html(policy.split('<main class="policy">')[1].split("</main>")[0])
st.caption(
    "Local installations may store PDFs on disk and use local password hashes and server-side session state instead of hosted authentication."
)

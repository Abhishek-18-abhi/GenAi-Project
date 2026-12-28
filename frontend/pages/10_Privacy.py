from pathlib import Path

import streamlit as st
from utils.api_client import api_try

policy = (Path(__file__).resolve().parents[2] / "public" / "privacy.html").read_text(
    encoding="utf8"
)
st.html(policy.split('<main class="policy">')[1].split("</main>")[0])

st.subheader("Additional platform disclosures")
st.markdown(
    """
- **Multi-format parsing:** Uploaded documents (including PDFs and other supported formats) are processed solely to extract text, structure, and searchable passages for your library and workspaces.
- **Study data:** Generated flashcards, quizzes, study notes, and progress tracking are stored with your account so you can review them across sessions and are removed when you delete the associated document or account.
- **Security activity logs:** Recent sign-ins, session revocations, password resets, and account security events may be logged with masked IP hints and timestamps to help you monitor account access.
- **JSON data export:** From **Profile → Security & Privacy**, you can request a downloadable JSON export (`documind-data-export.json`) of your account data where supported by the connected backend.
- **Retention & privacy preferences:** From **Profile → Security & Privacy**, you can configure document retention (`0` to keep indefinitely, or `7–3650` days) and manage optional privacy toggles (`essential_only`, analytics opt-in, and product emails).
""".strip()
)

st.subheader("Related documents & service info")
with st.expander("Terms & Conditions"):
    terms = (Path(__file__).resolve().parents[2] / "public" / "terms.html").read_text(encoding="utf8")
    body = terms.split('<main class="policy">')[1].split("</main>")[0]
    st.html(body.replace('<a href="/privacy.html">', "").replace('<a href="/status.html">', "").replace("</a>", ""))

if st.button("Check service status"):
    ok, data, _ = api_try("GET", "status", timeout=8)
    if ok and isinstance(data, dict) and data.get("status") == "ok":
        st.success("API and database are operational.")
    elif ok and isinstance(data, dict) and data.get("status") == "degraded":
        st.warning("Service is degraded. Please retry later.")
    else:
        st.error("Service status is unavailable. Please retry later.")

st.caption(
    "Local installations may store PDFs on disk and use local password hashes and server-side session state instead of hosted authentication."
)

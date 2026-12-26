from pathlib import Path

import streamlit as st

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
st.markdown(
    """
- **Terms & Conditions (`terms.html`):** Hosted deployments may publish Terms & Conditions at `/terms.html` alongside this privacy policy.
- **Service Status (`status.html`):** Hosted deployments may publish operational status and maintenance notices at `/status.html`.
""".strip()
)

st.caption(
    "Local installations may store PDFs on disk and use local password hashes and server-side session state instead of hosted authentication."
)

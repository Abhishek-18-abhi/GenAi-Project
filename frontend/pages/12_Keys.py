import streamlit as st
from utils.api_client import api

st.title("Developer keys")
st.caption(
    "Read-only access to your entire personal library. Use the X-API-Key header on developer endpoints. Keep keys out of browser code and source control."
)
scopes = {
    "metadata": "Document metadata only",
    "pages": "Metadata and extracted page text",
}
with st.form("create-key"):
    name = st.text_input("Key name", max_chars=60, placeholder="Research notebook")
    a, b = st.columns(2)
    scope = a.selectbox("Access", list(scopes), format_func=scopes.get)
    days = b.selectbox("Expires in days", [7, 30, 90])
    if st.form_submit_button("Create key", type="primary"):
        if name.strip():
            result = api(
                "POST",
                "keys",
                json={"name": name.strip(), "scope": scope, "days": days},
            )
            st.warning(
                "Copy the key now and store it securely. It disappears on the next interaction."
            )
            st.code(result["key"], language=None)
        else:
            st.warning("Enter a key name.")
st.subheader("Issued keys")
keys = api("GET", "keys")
if not keys:
    st.caption("No keys issued.")
for item in keys:
    kid = item["id"]
    with st.container(border=True):
        st.text(item["name"])
        expiry = "Expired" if item["expired"] else "Expires"
        st.caption(
            f"{scopes[item['scope']]} · {expiry} {item['expires_at'][:10]} · {item['calls']} calls · Last used {(item['last_used'] or 'never')[:10]}"
        )
        confirm = st.checkbox("Disable this key permanently", key="confirm" + kid)
        if st.button("Revoke", disabled=not confirm, key=kid):
            api("DELETE", "keys/" + kid)
            st.rerun()

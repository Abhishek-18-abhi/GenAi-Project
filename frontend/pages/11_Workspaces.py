import streamlit as st
from utils.api_client import api

st.title("Workspaces")
st.caption(
    "Readers can view extracted pages from shared PDFs. Your chats and summaries stay private."
)
uid = st.session_state.me["id"]


def change(method, path, **kwargs):
    api(method, path, **kwargs)
    st.rerun()


with st.expander("Create a workspace"):
    with st.form("create"):
        name = st.text_input("Workspace name", max_chars=80)
        if st.form_submit_button("Create") and name.strip():
            result = api("POST", "workspaces", json={"name": name.strip()})
            st.session_state.workspace = result["id"]
            st.rerun()

spaces = {}
for item in api("GET", "workspaces"):
    wid = item["id"]
    if item["accepted"]:
        spaces[wid] = (
            item["name"]
            + " · "
            + ("You own this" if item["owned"] else item["owner"])
            + " · "
            + wid[:6]
        )
    else:
        with st.container(border=True):
            st.text(f"{item['owner']} invited you to {item['name']}")
            yes, no = st.columns(2)
            if yes.button("Accept", key="accept" + wid):
                change("POST", f"workspaces/{wid}/accept")
            if no.button("Decline", key="decline" + wid):
                change("DELETE", f"workspaces/{wid}/members/{uid}")

if not spaces:
    st.info("Create a workspace or accept an invitation to start reading.")
    st.stop()
if st.session_state.get("workspace") not in spaces:
    st.session_state.pop("workspace", None)
wid = st.selectbox("Workspace", list(spaces), format_func=spaces.get, key="workspace")
path = "workspaces/" + wid
space = api("GET", path)
docs = {d["id"]: d for d in space["documents"]}
if space["owned"]:
    with st.expander("Manage readers and shared PDFs"):
        st.caption(
            "Invite an existing user. Invitations appear in Workspaces without sending email."
        )
        with st.form("invite" + wid):
            email = st.text_input("Reader email")
            if st.form_submit_button("Invite reader") and email.strip():
                change("POST", path + "/members", json={"email": email.strip()})
        for member in space["members"]:
            label, action = st.columns([4, 1])
            label.text(
                member["email"] + (" · Reader" if member["accepted"] else " · Pending")
            )
            if action.button("Remove", key=wid + member["user_id"]):
                change("DELETE", path + "/members/" + member["user_id"])
        available = {
            d["id"]: d["filename"]
            for d in api("GET", "documents")
            if d["status"] == "ready" and d["id"] not in docs
        }
        if available:
            selected = st.selectbox(
                "From your library",
                list(available),
                index=None,
                format_func=lambda k: available[k] + " · " + k[:6],
                key="add" + wid,
            )
            if st.button(
                "Share with all readers", disabled=not selected, key="share" + wid
            ):
                change("POST", path + "/documents/" + selected)
        else:
            st.caption("No other indexed PDFs to share.")

if docs:
    if st.session_state.get("doc" + wid) not in docs:
        st.session_state.pop("doc" + wid, None)
    left, right = st.columns([4, 1])
    did = left.selectbox(
        "Shared PDF",
        list(docs),
        format_func=lambda k: docs[k]["filename"] + " · " + k[:6],
        key="doc" + wid,
    )
    count = docs[did]["page_count"]
    number = right.number_input(f"Page of {count}", 1, count, key=wid + did)
    resource = path + "/documents/" + did
    with st.container(border=True):
        st.badge("Read only", color="green")
        st.text(
            api("GET", f"{resource}/pages/{number}")["content"]
            or "No text on this page."
        )
    if space["owned"] and st.button("Stop sharing this PDF", key="stop" + wid + did):
        change("DELETE", resource)
else:
    st.info("No PDFs shared yet.")
with st.expander("Workspace settings"):
    action = "Delete workspace" if space["owned"] else "Leave workspace"
    confirm = st.checkbox(
        "I understand that access will end. Original PDFs stay in the owner’s library.",
        key="confirm" + wid,
    )
    if st.button(action, disabled=not confirm, key="leave" + wid):
        change("DELETE", path if space["owned"] else path + "/members/" + uid)

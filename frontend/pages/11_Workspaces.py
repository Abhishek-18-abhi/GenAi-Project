import streamlit as st
from utils.api_client import api, api_optional, api_try

st.title("Workspaces")
st.caption(
    "Readers can view extracted pages from shared PDFs. Your chats and summaries stay private."
)
uid = st.session_state.me["id"]

ROLE_OPTIONS = ["admin", "editor", "viewer"]
APPROVAL_OPTIONS = ["approved", "pending", "rejected"]
APPROVAL_COLORS = {"approved": "green", "pending": "orange", "rejected": "red"}


def change(method, path, **kwargs):
    api(method, path, **kwargs)
    st.rerun()


def _items(payload, keys=("items", "comments", "events", "activity")) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            val = payload.get(key)
            if isinstance(val, list):
                return val
    return []


with st.expander("Create a workspace"), st.form("create"):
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
manager = space["owned"] or space.get("role") == "admin"
if space.get("department") or space.get("brand_name"):
    meta_parts = [p for p in (space.get("brand_name"), space.get("department")) if p]
    st.caption(" · ".join(meta_parts))
docs = {d["id"]: d for d in space["documents"]}
if space["owned"]:
    with st.expander("Manage readers and shared PDFs"):
        st.caption(
            "Invite an existing user. Invitations appear in Workspaces without sending email."
        )
        with st.form("invite" + wid):
            email = st.text_input("Reader email")
            days = st.number_input("Invitation expires in days", 1, 30, 7)
            if st.form_submit_button("Invite reader") and email.strip():
                change(
                    "POST",
                    path + "/members",
                    json={"email": email.strip(), "expires_days": days},
                )
        for member in space["members"]:
            member_id = member["user_id"]
            current_role = str(member.get("role") or "viewer").lower()
            if current_role not in ROLE_OPTIONS:
                current_role = "viewer"
            label, role_col, save_col, action = st.columns([3, 1.4, 1, 1])
            label.text(
                member["email"]
                + (" · Reader" if member["accepted"] else " · Pending")
                + f" · {current_role.title()}"
            )
            if member.get("expires_at"):
                label.caption("Expires " + member["expires_at"])
            selected_role = role_col.selectbox(
                "Role",
                ROLE_OPTIONS,
                index=ROLE_OPTIONS.index(current_role),
                label_visibility="collapsed",
                key=f"ws_role_{wid}_{member_id}",
            )
            if save_col.button("Save role", key=f"ws_save_role_{wid}_{member_id}"):
                ok, _, err = api_try(
                    "PATCH",
                    f"{path}/members/{member_id}/role",
                    json={"role": selected_role},
                )
                if ok:
                    st.success(f"Updated role to {selected_role}.")
                    st.rerun()
                else:
                    st.warning(err or "Role updates are not available yet.")
            if action.button("Remove", key=wid + member_id):
                change("DELETE", path + "/members/" + member_id)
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
            minimum = st.selectbox(
                "Minimum role", ["viewer", "editor", "admin"], key="minimum" + wid
            )
            collection = st.text_input(
                "Document department", max_chars=120, key="collection" + wid
            )
            pending = st.checkbox("Require approval", key="pending" + wid)
            if st.button("Share document", disabled=not selected, key="share" + wid):
                change(
                    "POST",
                    path + "/documents/" + selected,
                    json={
                        "department": collection.strip(),
                        "minimum_role": minimum,
                        "approval_status": "pending" if pending else "approved",
                    },
                )
        else:
            st.caption("No other indexed PDFs to share.")

if manager:
    with st.expander("Team usage"):
        if st.button("Show last 30 days", key="stats" + wid):
            stats = api("GET", path + "/usage")
            for name, count in stats.items():
                st.text(f"{name.replace('_', ' ').title()} · {count}")

if docs:
    with st.expander("Workspace knowledge"):
        departments = sorted(
            {d["department"] for d in docs.values() if d.get("department")}
        )
        department = st.selectbox(
            "Search department",
            ["", *departments],
            format_func=lambda d: d or "All departments",
            key="dept" + wid,
        )
        query = st.text_input(
            "Search shared documents", max_chars=300, key="search" + wid
        )
        if st.button("Find passages", key="find" + wid) and query.strip():
            hits = api(
                "GET",
                path + "/knowledge",
                params={"q": query, "department": department},
            )
            if not hits["items"]:
                st.info("No matching passages.")
            for hit in hits["items"]:
                st.text(f"{hit['filename']} · Page {hit['page_number']}")
                st.text(hit["excerpt"].replace("<b>", "").replace("</b>", ""))
    if st.session_state.get("doc" + wid) not in docs:
        st.session_state.pop("doc" + wid, None)
    left, right = st.columns([4, 1])
    did = left.selectbox(
        "Shared PDF",
        list(docs),
        format_func=lambda k: docs[k]["filename"] + " · " + k[:6],
        key="doc" + wid,
    )
    current_doc = docs[did]
    approval_status = str(current_doc.get("approval_status") or "approved").lower()
    if approval_status not in APPROVAL_OPTIONS:
        approval_status = "pending"
    count = current_doc["page_count"]
    number = right.number_input(f"Page of {count}", 1, count, key=wid + did)
    resource = path + "/documents/" + did
    with st.container(border=True):
        badge_col, status_col = st.columns([1, 2])
        badge_col.badge("Read only", color="green")
        status_col.badge(
            f"Approval: {approval_status}",
            color=APPROVAL_COLORS.get(approval_status, "gray"),
        )
        st.text(
            api("GET", f"{resource}/pages/{number}")["content"]
            or "No text on this page."
        )
    if manager:
        ap_col, ap_btn_col, stop_col = st.columns([2, 1.2, 2])
        chosen_status = ap_col.selectbox(
            "Document approval status",
            APPROVAL_OPTIONS,
            index=APPROVAL_OPTIONS.index(approval_status),
            key=f"ws_approval_{wid}_{did}",
        )
        if ap_btn_col.button("Save status", key=f"ws_save_approval_{wid}_{did}"):
            ok, _, err = api_try(
                "PATCH",
                f"{resource}/approval",
                json={"status": chosen_status},
            )
            if ok:
                st.success(f"Approval status updated to {chosen_status}.")
                st.rerun()
            else:
                st.warning(err or "Approval status updates are not available yet.")
    if space["owned"]:
        with st.expander("Document access"):
            minimum = st.selectbox(
                "Minimum role",
                ROLE_OPTIONS,
                index=ROLE_OPTIONS.index(current_doc.get("minimum_role", "viewer")),
                key="access" + did + wid,
            )
            collection = st.text_input(
                "Department",
                value=current_doc.get("department") or "",
                max_chars=120,
                key="collection" + did + wid,
            )
            if st.button("Save access", key="save" + did + wid):
                change(
                    "PATCH",
                    resource + "/permissions",
                    json={"minimum_role": minimum, "department": collection.strip()},
                )
        st.caption("Stopping sharing deletes the document’s workspace discussion.")
        if stop_col.button("Stop sharing this PDF", key="stop" + wid + did):
            change("DELETE", resource)
else:
    st.info("No PDFs shared yet.")

with st.expander("Comments"):
    comments_key = f"ws_comments_open_{wid}"
    if not st.session_state.get(comments_key):
        if st.button("Load comments", key=f"ws_comments_btn_{wid}"):
            st.session_state[comments_key] = True
            st.rerun()
    else:
        payload = api_optional("GET", f"{path}/comments", default=None)
        if payload is None:
            st.info("Workspace comments are not available yet.")
        else:
            comments = _items(payload, ("items", "comments"))
            if not comments:
                st.caption("No comments yet.")
            for c in comments:
                author = c.get("author") or c.get("author_email") or "Member"
                ts = c.get("created_at") or ""
                with st.container(border=True):
                    st.caption(f"{author} · {ts}" if ts else str(author))
                    if c.get("document_id") in docs:
                        st.text(
                            docs[c["document_id"]]["filename"]
                            + (
                                f" · Page {c['page_number']}"
                                if c.get("page_number")
                                else ""
                            )
                        )
                    if c.get("parent_id"):
                        st.caption("Reply to " + c["parent_id"][:8])
                    else:
                        st.caption(
                            c.get("kind", "comment").title() + " · " + c["id"][:8]
                        )
                    st.text(c.get("content") or c.get("body") or "")
            roots = {c["id"]: c for c in comments if not c.get("parent_id")}
            thread = st.selectbox(
                "Reply to",
                ["", *roots],
                format_func=lambda k: (
                    (roots[k].get("body") or roots[k].get("content") or "")[:50]
                    if k
                    else "New conversation"
                ),
                key="thread" + wid,
            )
            kind = "comment"
            if manager or space.get("role") == "editor":
                kind = st.selectbox(
                    "Post type",
                    ["comment", "note"]
                    + (["annotation"] if docs and not thread else []),
                    key="kind" + wid,
                )
            st.caption(
                "Mention a teammate with @email. Annotations refer to the selected page."
            )
            with st.form(f"ws_comment_form_{wid}"):
                body = st.text_area(
                    "Add a comment", max_chars=2000, key=f"ws_comment_body_{wid}"
                )
                if st.form_submit_button("Post comment") and body.strip():
                    ok, _, err = api_try(
                        "POST",
                        f"{path}/comments",
                        json={
                            "body": body.strip(),
                            **({"kind": kind} if kind != "comment" else {}),
                            **(
                                {"document_id": did, "page_number": number}
                                if kind == "annotation"
                                else {}
                            ),
                            **(
                                {
                                    "parent_id": thread,
                                    "document_id": roots[thread].get("document_id"),
                                }
                                if thread
                                else {}
                            ),
                        },
                    )
                    if ok:
                        st.success("Comment posted.")
                        st.rerun()
                    else:
                        st.warning(err or "Could not post comment right now.")

with st.expander("Activity History"):
    activity_key = f"ws_activity_open_{wid}"
    if not st.session_state.get(activity_key):
        if st.button("Load activity history", key=f"ws_activity_btn_{wid}"):
            st.session_state[activity_key] = True
            st.rerun()
    else:
        payload = api_optional("GET", f"{path}/activity", default=None)
        if payload is None:
            st.info("Activity history is not available yet.")
        else:
            events = _items(payload, ("items", "events", "activity"))
            if not events:
                st.caption("No activity recorded yet.")
            for ev in events:
                action_name = ev.get("action") or "event"
                actor = ev.get("actor") or ev.get("actor_email") or "System"
                ts = ev.get("created_at") or ""
                summary = ev.get("summary") or ev.get("detail") or ""
                with st.container(border=True):
                    st.caption(f"{action_name} · {actor}" + (f" · {ts}" if ts else ""))
                    if summary:
                        st.text(str(summary))

with st.expander("Workspace settings"):
    if space["owned"] and not docs:
        accepted = {m["user_id"]: m["email"] for m in space["members"] if m["accepted"]}
        if accepted:
            st.caption("After transfer you become a workspace administrator.")
            target = st.selectbox(
                "New owner",
                list(accepted),
                format_func=accepted.get,
                key="target" + wid,
            )
            confirmation = st.text_input(
                "Type TRANSFER to confirm", key="transfer" + wid
            )
            if st.button(
                "Transfer ownership",
                disabled=confirmation != "TRANSFER",
                key="confirmTransfer" + wid,
            ):
                change(
                    "POST",
                    path + "/transfer",
                    json={"new_owner_id": target, "confirm": confirmation},
                )
    if manager:
        st.subheader("Branding & department")
        with st.form(f"ws_branding_form_{wid}"):
            dept = st.text_input(
                "Department",
                value=str(space.get("department") or ""),
                max_chars=120,
                key=f"ws_dept_{wid}",
            )
            brand_name = st.text_input(
                "Brand / team label",
                value=str(space.get("brand_name") or ""),
                max_chars=120,
                key=f"ws_brand_name_{wid}",
            )
            brand_color = st.text_input(
                "Brand accent color (hex)",
                value=str(space.get("brand_color") or ""),
                max_chars=16,
                key=f"ws_brand_color_{wid}",
            )
            if st.form_submit_button("Save branding"):
                settings_payload = {
                    "department": dept.strip(),
                    "brand_name": brand_name.strip(),
                    "brand_color": brand_color.strip(),
                }
                ok, _, err = api_try(
                    "PATCH",
                    f"{path}/settings",
                    json=settings_payload,
                )
                if ok:
                    st.success("Workspace branding updated.")
                    st.rerun()
                else:
                    st.warning(
                        err or "Workspace branding settings are not available yet."
                    )
    action = "Delete workspace" if space["owned"] else "Leave workspace"
    confirm = st.checkbox(
        "I understand that access will end. Original PDFs stay in the owner’s library.",
        key="confirm" + wid,
    )
    if st.button(action, disabled=not confirm, key="leave" + wid):
        change("DELETE", path if space["owned"] else path + "/members/" + uid)

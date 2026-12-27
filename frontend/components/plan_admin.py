"""Platform plan proposals, account access and inquiry decisions."""

from urllib.parse import quote, urlencode

import streamlit as st
from utils.api_client import api

STATES = ["New", "Under review", "Awaiting response", "Approved", "Rejected", "Resolved"]


def manage_account(user):
    uid = user["id"]
    if st.button("Account activity", key=f"activity_{uid}"):
        rows = api("GET", "admin/audit?" + urlencode({"q": uid}))["items"]
        if not rows:
            st.caption("No recorded account changes.")
        for item in rows:
            st.text(f"{item['created_at']} · {item['action']}")
    if not (user["complimentary"] or user["can_grant"]):
        return
    with st.expander("Manage access"):
        choices = ["Business", "Pro"]
        if user["complimentary"]:
            choices.append("Free")
        plan = st.selectbox("Plan", choices, key=f"tier_{uid}")
        expiry = None
        if plan != "Free":
            expiry = st.date_input("Access through (UTC)", value=None, key=f"expiry_{uid}")
            st.caption("Leave blank for access until revoked. Choose a date within one year for a trial.")
        confirm = st.checkbox("Confirm replacing current access", key=f"replace_{uid}_{plan}_{expiry}")
        if st.button("Apply access", key=f"apply_{uid}", disabled=not confirm):
            api("PATCH", f"admin/users/{quote(uid, safe='')}/access",
                json={"plan":plan,"expected":user["plan"],"expires":expiry.isoformat() if expiry else None})
            st.session_state.admin_action_notice = "Access updated."
            st.rerun()


def review_inquiry(item):
    iid = str(item["id"])
    st.text(f"Request {iid} · {item.get('name') or 'Applicant'}")
    if item.get("response"):
        st.text("Last response · " + item["response"])
    with st.expander("Review inquiry"):
        status = st.selectbox("Status", STATES, index=STATES.index(item["status"]),key=f"status_{iid}")
        response = st.text_area("In-app reply",max_chars=1500,key=f"reply_{iid}")
        st.caption("Choose Awaiting response to request information. Approval leaves access unchanged.")
        confirmed = st.checkbox("Confirm sending this update",key=f"send_{iid}_{status}")
        if st.button("Notify applicant",key=f"notify_{iid}",disabled=not confirmed):
            if status=="Awaiting response" and not response.strip():
                st.error("Include a question for the applicant.")
            elif status==item["status"] and not response.strip():
                st.error("Change the status or enter a reply.")
            else:
                api("PATCH","admin/inquiries/"+quote(iid,safe=""),json={"status":status,"response":response.strip()})
                st.session_state.pop(f"reply_{iid}",None)
                st.session_state.pop(f"send_{iid}_{status}",None)
                st.rerun()
        grant = st.checkbox("Confirm complimentary Business until revoked for this Free account",key=f"grant_{iid}")
        if st.button("Grant Business separately", key=f"business_{iid}",disabled=not grant):
            api("PATCH","admin/users/"+quote(item["user_id"],safe="")+"/access",
                json={"expected":"Free","plan":"Business"})
            st.success("Business granted. Inquiry status is unchanged.")


def proposals(display_email):
    if not st.session_state.get("manage_plan_drafts"):
        if st.button("Edit plan drafts and view subscriptions"):
            st.session_state.manage_plan_drafts=True
            st.rerun()
        return
    st.caption("Draft changes leave customer access and billing unchanged. Use Users to manage complimentary access.")
    for row in api("GET","admin/plans")["items"]:
        plan=row["plan"]
        with st.expander(f"{plan} · ₹{row['price']:,} per month"):
            with st.form("draft_"+plan):
                price=st.number_input("Monthly price (₹)",0 if plan=="Free" else 1,1000000,row["price"],disabled=plan=="Free")
                docs=st.number_input("PDFs per month",1,1000,row["documents"])
                pages=None
                if plan=="Business":
                    st.caption("Business retains its page policy and processing safeguards.")
                else:
                    pages=st.number_input("Pages per PDF",1,300,row["pages"])
                days=st.number_input("Trial days",1,365,row["trial_days"])
                features=st.multiselect("Proposed features",["multi_format_import","priority_indexing","branding","audit_exports"],
                    row["features"],format_func=lambda v:v.replace("_"," ").title())
                confirm=st.checkbox("Confirm draft changes")
                if st.form_submit_button("Save draft"):
                    if confirm:
                        api("PATCH","admin/plans/"+plan,json={"price":price,"documents":docs,"pages":pages,"trial_days":days,"features":features})
                        st.rerun()
                    else:
                        st.warning("Confirm the changes before saving.")
    st.subheader("Subscription history")
    offset=st.session_state.get("subscription_offset",0)
    result=api("GET",f"admin/subscriptions?offset={offset}")
    if not result["items"]:
        st.caption("No subscription history yet.")
    for item in result["items"]:
        expiry=item.get("expires") or "No expiry recorded"
        if expiry.startswith("9999"):
            expiry="Until revoked"
        st.text(f"{display_email(item['email'])} · {item['plan']} · {item['status']} · "
                f"{'Complimentary' if item['complimentary'] else 'Standard'} · {item['started']} – {expiry}")
    if offset and st.button("Previous subscriptions"):
        st.session_state.subscription_offset=max(0,offset-20)
        st.rerun()
    if result["more"] and st.button("Next subscriptions"):
        st.session_state.subscription_offset=offset+20
        st.rerun()


import streamlit as st
from utils.api_client import api

st.title("Plan & usage")
if st.session_state.get("billing_contact"):
    st.subheader("Request Team access")
    st.caption("An administrator will review your request and reply to your signed-in account email. You can keep your current plan during review.")
    if st.button("Back to plans"):
        st.session_state.pop("billing_contact", None)
        st.session_state.pop("billing_contact_sent", None)
        st.rerun()
    if st.session_state.get("billing_contact_sent"):
        st.success("Team request sent for administrator review.")
        st.stop()
    with st.form("team_contact"):
        organization = st.text_input("Organization (optional)", max_chars=120, key="contact_org")
        team_size = st.number_input("Team size", min_value=1, max_value=100000, value=1, step=1, key="contact_size")
        message = st.text_area("Message", max_chars=2000, key="contact_message")
        submit = st.form_submit_button("Send request", type="primary")
    if submit:
        if len(message.strip()) < 10:
            st.error("Please enter a message of at least 10 characters.")
        else:
            result = api("POST", "contact", json={
                "organization": organization.strip(), "team_size": int(team_size),
                "message": message.strip(),
            })
            if result.get("ok"):
                st.session_state.billing_contact_sent = True
                st.rerun()
            st.error("Your inquiry could not be sent. Please retry.")
    st.stop()

data = api("GET", "usage")
usage, sub = data["usage"], data["subscription"]
st.subheader(f"{usage['name']} · resets {usage['period_end']}")
for label, used, limit in [
    ("Documents", usage["documents_processed"], usage["monthly_documents"]),
    (
        "Questions",
        usage["questions_asked"],
        usage["monthly_questions"] or usage["fair_use"],
    ),
]:
    st.progress(min(1.0, used / limit), text=f"{label} · {used} of {limit}")
st.caption(
    f"{usage['tokens_used']:,} model tokens · {usage['pages_processed']:,} pages"
)
a = data["activity"]
st.caption(f"Workspaces owned · {a.get('owned_spaces', 0)} / 10")
for label, used, maximum in [
    ("Token budget", a["budget_tokens"], usage["monthly_tokens"]),
    ("Storage (MB)", round(a["storage_bytes"] / 1048576, 2), usage["stored_mb"]),
    ("Summaries today", a["summaries_today"], usage["summaries_daily"]),
    (
        "Estimated AI budget (USD)",
        a["budget_micros"] / 1000000,
        usage["monthly_cents"] / 100,
    ),
]:
    st.progress(
        min(1.0, used / max(maximum, 0.000001)), text=f"{label} · {used} of {maximum}"
    )
st.caption("Budget totals include reservations. Limits reset in UTC.")
st.subheader("Recent usage")
st.dataframe(data["history"])
checkout_plan = st.session_state.get("billing_checkout_plan")
if checkout_plan in ("Pro", "Team") and not sub:
    is_business = checkout_plan == "Team"
    display_name = "Business" if is_business else "Pro"
    amount = "₹20,000" if is_business else "₹2,499"
    plan_info = next((item for item in data["plans"] if item["name"] == checkout_plan), {})
    st.subheader(f"{display_name} checkout · TEST MODE")
    st.warning(
        "TEST MODE — NO REAL MONEY WILL BE DEDUCTED. Do not enter real card or bank details. "
        "This runs locally without contacting any payment gateway."
    )
    st.metric(f"{display_name} Plan Amount (Test Mode)", f"{amount} / month")
    if is_business:
        st.write("1,000 PDFs / month · Unlimited pages · Shared workspaces & priority support.")
        st.caption("Need more than 1,000 PDFs/month? Contact our team or request access from an admin.")
        if st.button("Contact team / Request admin access"):
            del st.session_state["billing_checkout_plan"]
            st.session_state.billing_contact = True
            st.rerun()
    else:
        st.write(
            f"{plan_info.get('monthly_documents', 100)} PDFs / month · "
            f"{plan_info.get('max_pages', 300)} pages · {plan_info.get('max_mb', 50)} MB each"
        )
    if st.button("Back to plans"):
        del st.session_state["billing_checkout_plan"]
        st.rerun()
    method = st.radio(
        "Choose payment method",
        ["Scan QR Code", "UPI ID", "Card Details"],
        horizontal=True,
        key="test_pay_method",
    )
    if method == "Scan QR Code":
        st.info(f"TEST QR CODE — Amount: **{amount}** (Placeholder only; not a real payment QR.)")
    elif method == "UPI ID":
        st.text_input("UPI ID (test only, e.g. demo@upi)", key="test_upi_id", max_chars=100)
    else:
        st.text_input("Cardholder name (test only)", key="test_card_name", max_chars=80)
        st.text_input("Card number (test only — do not use a real card)", key="test_card_num", max_chars=23)
        c1, c2 = st.columns(2)
        c1.text_input("Expiry (MM/YY)", key="test_card_exp", max_chars=7)
        c2.text_input("CVV", type="password", key="test_card_cvv", max_chars=4)
    if st.button(f"Pay {amount} (Test Mode)", type="primary"):
        for k in ("test_upi_id", "test_card_name", "test_card_num", "test_card_exp", "test_card_cvv"):
            st.session_state.pop(k, None)
        st.info(
            f"**Payment Mode is currently in Test Mode**\n\n"
            f"Plan: {display_name} · Amount shown: {amount} · "
            f"No money was deducted from your account and your plan was not changed."
        )
else:
    st.subheader("Plan options")
    for col, item in zip(st.columns(3), data["plans"]):
        with col.container(border=True):
            st.subheader("Business" if item["name"] == "Team" else item["name"])
            if item["name"] == usage["name"]:
                st.caption("Current plan")
            if item["name"] == "Pro":
                st.caption("₹2,499 / month")
            if item["name"] == "Team":
                st.caption("Business · ₹20,000 / month")
                st.write("1,000 PDFs / month · Unlimited pages")
                st.caption("Need more? Contact team or request access from an admin.")
                if st.button("Choose Business", key="contact_team"):
                    st.session_state.billing_checkout_plan = "Team"
                    st.rerun()
                continue
            if not item["active"]:
                st.caption("Coming soon")
                continue
            st.write(f"{item['monthly_documents']} PDFs / month")
            st.write(f"{item['max_pages']} pages · {item['max_mb']} MB each")
            st.write(
                f"{item['monthly_questions']} questions"
                if item["monthly_questions"]
                else "Unlimited questions subject to fair use"
            )
            if item["name"] == "Pro" and not sub:
                if st.button("Choose Pro", key="choose_pro"):
                    st.session_state["billing_checkout_plan"] = "Pro"
                    st.rerun()

if sub and sub.get("provider") == "complimentary":
    st.info("Your administrator has granted you complimentary Pro access.")
elif not sub:
    if data["billing_enabled"] and st.button("Upgrade to Pro", type="primary"):
        api("POST", "billing/checkout")
        st.rerun()
else:
    if (
        sub["status"] == "pending"
        and sub.get("checkout_url", "")
        and sub["checkout_url"].startswith("https://")
    ):
        st.link_button("Review price and pay on Razorpay", sub["checkout_url"])
        st.button("Refresh payment status")
    if sub["status"] == "canceling":
        st.info(f"Your plan changes to Free on {sub['period_end'][:10]}.")
    else:
        confirmed = st.checkbox(
            "Cancel checkout"
            if sub["status"] == "pending"
            else "Switch to Free at the end of this billing cycle"
        )
        if st.button("Confirm cancellation", disabled=not confirmed):
            api("POST", "billing/cancel")
            st.rerun()

st.subheader("Payment receipts")
offset = st.session_state.get("receipt_offset", 0)
receipts = api("GET", f"billing/receipts?offset={offset}")
if not receipts["items"]:
    st.caption("No captured payments yet.")
for item in receipts["items"]:
    st.download_button(
        f"{item['date'][:10]} · {item['amount']} · Download receipt",
        item["text"],
        f"DocuMind-{item['id']}.txt",
        "text/plain",
        key=item["id"],
    )
if offset and st.button("Previous receipts"):
    st.session_state.receipt_offset = offset - 20
    st.rerun()
if receipts["more"] and st.button("Next receipts"):
    st.session_state.receipt_offset = offset + 20
    st.rerun()

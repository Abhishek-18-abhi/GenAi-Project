import streamlit as st
from utils.api_client import api

st.title("Plan & usage")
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
if checkout_plan == "Pro" and not sub:
    pro = next((item for item in data["plans"] if item["name"] == "Pro"), {})
    st.subheader("Review Pro plan")
    st.write(f"Selected plan: **{pro.get('name', 'Pro')}**")
    st.write(f"{pro.get('monthly_documents', 0)} PDFs / month")
    st.write(f"{pro.get('max_pages', 0)} pages · {pro.get('max_mb', 0)} MB each")
    st.write(
        f"{pro['monthly_questions']} questions"
        if pro.get("monthly_questions")
        else "Unlimited questions subject to fair use"
    )
    if not data["billing_enabled"]:
        st.info("Paid upgrades are currently unavailable.")
    if st.button("Back to plans"):
        del st.session_state["billing_checkout_plan"]
        st.rerun()
    if data["billing_enabled"] and st.button("Continue to checkout", type="primary"):
        api("POST", "billing/checkout")
        st.rerun()
    st.subheader("Checkout simulator · TEST / SIMULATED")
    st.caption(
        "This browser only demonstration never contacts Razorpay, changes your plan, or charges money."
    )
    for outcome in ("success", "failure", "cancellation"):
        if st.button("Simulate " + outcome):
            st.info(
                "Simulated " + outcome + ". No money was charged or plan changed."
            )
else:
    st.subheader("Plan options")
    for col, item in zip(st.columns(3), data["plans"]):
        with col.container(border=True):
            st.subheader(item["name"])
            if item["name"] == usage["name"]:
                st.caption("Current plan")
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

if not sub:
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

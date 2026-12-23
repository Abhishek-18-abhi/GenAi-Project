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
st.subheader("Plan options")
for col, item in zip(st.columns(3), data["plans"]):
    with col.container(border=True):
        st.subheader(item["name"])
        if not item["active"]:
            st.caption("This paid plan is currently unavailable.")
            continue
        st.write(f"{item['monthly_documents']} PDFs / month")
        st.write(f"{item['max_pages']} pages · {item['max_mb']} MB each")
        st.write(
            f"{item['monthly_questions']} questions"
            if item["monthly_questions"]
            else "Unlimited questions subject to fair use"
        )
st.subheader("Checkout simulator · TEST / SIMULATED")
st.caption(
    "Try simulated checkout. This browser only demonstration never contacts "
    "Razorpay, changes your plan, or charges money."
)
with st.expander("Try simulated checkout · TEST / SIMULATED"):
    for outcome in ("success", "failure", "cancellation"):
        if st.button("Simulate " + outcome):
            st.info(
                "Simulated " + outcome + ". No money was charged or plan changed."
            )

if not sub and not data["billing_enabled"]:
    st.info("Paid upgrades are currently unavailable.")
elif not sub:
    if st.button("Upgrade to Pro", type="primary"):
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

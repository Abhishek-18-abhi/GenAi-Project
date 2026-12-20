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
for col, item in zip(st.columns(3), data["plans"]):
    with col.container(border=True):
        st.subheader(item["name"])
        if not item["active"]:
            st.caption("Shared workspaces coming soon")
            continue
        st.write(f"{item['monthly_documents']} PDFs / month")
        st.write(f"{item['max_pages']} pages · {item['max_mb']} MB each")
        st.write(
            f"{item['monthly_questions']} questions"
            if item["monthly_questions"]
            else "Unlimited questions subject to fair use"
        )
if not sub:
    if st.button("Upgrade to Pro", type="primary"):
        api("POST", "billing/checkout")
        st.rerun()
else:
    if sub["status"] == "pending":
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

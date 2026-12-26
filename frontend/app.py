"""Streamlit entry point. Only this process holds the user's API tokens."""

from pathlib import Path

import streamlit as st
from utils.api_client import api, signout

st.set_page_config(
    page_title="DocuMind AI", page_icon="📖", layout="wide", initial_sidebar_state="expanded"
)
st.html(
    "<style>" + (Path(__file__).parent / "assets/style.css").read_text() + "</style>"
)
with st.sidebar:
    st.markdown(
        '<div class="brand"><span>▤</span> DocuMind <small>AI</small></div>',
        unsafe_allow_html=True,
    )
if "tokens" not in st.session_state:
    pages = [st.Page("pages/1_Login.py", title="Sign in", icon=":material/login:")]
else:
    me = api("GET", "auth/me")
    st.session_state.me = me
    reading = [
        st.Page("pages/0_Home.py", title="Home", icon=":material/home:"),
        st.Page(
            "pages/2_Dashboard.py", title="Library", icon=":material/library_books:"
        ),
        st.Page("pages/4_Chat.py", title="Chat", icon=":material/forum:"),
        st.Page("pages/5_Summaries.py", title="Summaries", icon=":material/subject:"),
        st.Page("pages/12_Study.py", title="Study Center", icon=":material/school:"),
    ]
    account = [
        st.Page(
            "pages/6_Billing.py", title="Plan & usage", icon=":material/credit_card:"
        ),
        st.Page("pages/8_Profile.py", title="Profile", icon=":material/person:"),
    ]
    if me["role"] == "admin":
        account.append(
            st.Page("pages/7_Admin.py", title="Admin", icon=":material/monitoring:")
        )
    organize = [
        st.Page("pages/9_Tools.py", title="Document tools", icon=":material/build:"),
        st.Page("pages/13_Intelligence.py", title="Intelligence", icon=":material/auto_awesome:"),
        st.Page("pages/11_Workspaces.py", title="Workspaces", icon=":material/groups:"),
    ]
    pages = {"Read": reading, "Organize": organize, "Account": account}
privacy = st.Page(
    "pages/10_Privacy.py", title="Privacy policy", icon=":material/privacy_tip:"
)
if isinstance(pages, dict):
    pages["Account"].append(privacy)
else:
    pages.append(privacy)
page = st.navigation(pages)
with st.sidebar:
    if "tokens" in st.session_state:
        st.divider()
        st.text(me["name"])
        st.caption(me["email"])
        if st.button("Sign out", icon=":material/logout:", use_container_width=True):
            signout()
    else:
        st.caption("PDF reading workspace")
page.run()

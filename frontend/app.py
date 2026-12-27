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
    if me["role"] != "admin":
        st.session_state.pop("admin_mode", None)
        st.session_state.pop("admin_pro_pending", None)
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
        st.Page("pages/14_Support.py", title="Help & Support", icon=":material/help:"),
    ]
    organize = [
        st.Page("pages/9_Tools.py", title="Document tools", icon=":material/build:"),
        st.Page("pages/13_Intelligence.py", title="Intelligence", icon=":material/auto_awesome:"),
        st.Page("pages/11_Workspaces.py", title="Workspaces", icon=":material/groups:"),
    ]
    if me["role"] == "admin" and st.session_state.get("admin_mode"):
        pages = {
            "Admin Panel": [st.Page("pages/7_Admin.py", title="Dashboard", icon=":material/dashboard:")],
            "Account": [account[1]],
        }
    else:
        pages = {"Read": reading, "Organize": organize, "Account": account}
privacy = st.Page(
    "pages/10_Privacy.py", title="Privacy policy", icon=":material/privacy_tip:"
)
if isinstance(pages, dict):
    pages["Account"].append(privacy)
else:
    pages.append(privacy)
page = st.navigation(pages)
if st.session_state.pop("mode_changed", False) and "tokens" in st.session_state:
    st.switch_page("pages/7_Admin.py" if st.session_state.get("admin_mode") else "pages/0_Home.py")
with st.sidebar:
    if "tokens" in st.session_state:
        st.divider()
        st.text(me["name"])
        st.caption(me["email"])
        if me["role"] == "admin":
            admin_mode = bool(st.session_state.get("admin_mode"))
            def switch_mode():
                st.session_state.admin_mode = not admin_mode
                st.session_state.mode_changed = True
                st.session_state.pop("admin_pro_pending", None)

            st.button("Switch to User Mode" if admin_mode else "Switch to Admin Panel",
                      icon=":material/swap_horiz:", key="mode_switch", use_container_width=True,
                      on_click=switch_mode)
        if st.button("Sign out", icon=":material/logout:", use_container_width=True):
            signout()
    else:
        st.caption("PDF reading workspace")
page.run()

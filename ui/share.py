"""Share page: send the paper account's daily numbers to a private GitHub repository for Claude."""
from __future__ import annotations

from urllib.parse import urlencode

import streamlit as st

from tradebot import share
from ui import common


def key_link(repo: str) -> str:
    """GitHub's form for a new access key, with everything filled in except the repository."""
    return "https://github.com/settings/personal-access-tokens/new?" + urlencode({
        "name": "Trading bot NAS", "description": "Lets the NAS save paper trading numbers",
        "target_name": repo.split("/")[0], "expires_in": 366, "contents": "write"})


def render(cfg: dict) -> None:
    common.page_header("Share with Claude", "Sends your paper account's numbers to a private GitHub repository every "
                       "weekday evening, so Claude's weekly check can use your real fills.")
    repo = share.repo(cfg)
    short = repo.split("/")[-1]
    if share.has_key():
        st.success(f"On. The numbers go to {repo} after each evening snapshot, while paper trading is on.")
        c1, c2 = st.columns(2)
        if c1.button("Send now", type="primary", width="stretch"):
            _send(cfg)
        if c2.button("Turn off and delete the key", width="stretch"):
            share.forget_key()
            st.rerun()
    else:
        st.markdown(f"1. [Open GitHub's access key form]({key_link(repo)}). Name, expiry and permission are filled in.\n"
                    f"2. Under **Repository access**, choose **Only select repositories** and pick **{short}**.\n"
                    "3. Press **Generate token** and copy the key.\n"
                    "4. Paste it here. It works for a year.")
        with st.form("share_key", clear_on_submit=True, border=False):
            key = st.text_input("Access key", type="password")
            if st.form_submit_button("Save and send a first test", type="primary"):
                try:
                    share.save_key(key)
                except share.ShareError as e:
                    st.error(str(e))
                else:
                    if _send(cfg):
                        st.rerun()
                    share.forget_key()
    st.caption("Sent: account value, positions, fills, the paper bot's log and its settings. Never sent: your "
               "passwords, your account number or the key itself. The key can only change that one repository.")
    if st.session_state.pop("share_sent", False):
        st.toast("Sent. Claude can read it now.")


def _send(cfg: dict) -> bool:
    try:
        with st.spinner("Sending..."):
            share.send(cfg)
    except share.ShareError as e:
        st.error(str(e))
        return False
    st.session_state["share_sent"] = True
    return True

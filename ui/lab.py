"""Lab page: what AI agents (or you) are trying in the strategy lab, and the strategies
they crystallized. Putting one on the paper account is your call, here or on the Paper page."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

from tradebot import activity, lab, lab_server, library
from ui.common import page_header, save_config
from ui.lab_status import badge_html, sidebar_badge  # noqa: F401  (sidebar_badge: kept for old imports)


def _crystallized() -> list[dict]:
    out = []
    for name in library.names():
        for v in library.versions(name):
            spec = library.load(f"{name}/v{v:03d}")
            if spec.get("crystallized"):
                out.append(spec)
    return sorted(out, key=lambda s: s["crystallized"].get("date", ""), reverse=True)


_ICON = {"running": "⏳", "done": "✅", "error": "⚠️", "lost": "❔"}


@st.fragment(run_every=5)
def live_feed(limit: int = 40) -> None:
    """What agents are doing, newest first. Refreshes every five seconds."""
    s = activity.status()
    st.markdown(badge_html(s), unsafe_allow_html=True)
    ev = activity.events(limit)
    if not ev:
        st.caption("Nothing yet. When an agent uses the lab, each step shows up here as it happens.")
        return
    for e in ev:
        when = datetime.fromtimestamp(e["started"]).strftime("%H:%M:%S")
        head = f"{_ICON.get(e['state'], '')} **{e['label']}**" + (f" · `{e['ref']}`" if e.get("ref") else "")
        meta = f"{when} · {e.get('agent', '')}" + (f" · {e['secs']}s" if e.get("secs") is not None else "")
        if e["state"] == "running":
            meta += f" · running for {int(datetime.now().timestamp() - e['started'])}s"
        st.markdown(f"{head}<br><small>{meta}</small>", unsafe_allow_html=True)
        if e.get("summary"):
            st.caption(e["summary"])


def _host() -> str:
    """The name this browser used to reach the app (e.g. the NAS's Tailscale name)."""
    try:
        host = st.context.headers.get("Host", "") or ""
    except Exception:  # noqa: BLE001
        host = ""
    host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return host or "<nas-tailscale-name>"


def connection_box() -> None:
    """Start/stop the MCP server that lets AI agents use the lab."""
    s = lab_server.status()
    with st.container(border=True):
        dot = "#1f8a4c" if s["listening"] else ("#e8a33d" if s["running"] else "#9aa0ad")
        state = ("On, since " + str(s["started"])) if s["listening"] else ("Starting" if s["running"] else "Off")
        st.markdown(f'**AI connection** <span class="tb-dot" style="background:{dot}"></span>{state}',
                    unsafe_allow_html=True)
        st.caption("Lets Claude or another AI agent use the lab tools (draft, backtest, check, crystallize). "
                   "It can't touch the paper account.")
        c1, c2 = st.columns([1, 2])
        if s["running"]:
            if c1.button("Stop", key="mcp_stop", width="stretch"):
                lab_server.stop()
                st.rerun()
        elif c1.button("Start", key="mcp_start", type="primary", width="stretch"):
            try:
                lab_server.start(s["port"])
            except RuntimeError as e:
                st.error(str(e))
            else:
                st.rerun()
        auto = c2.toggle("Start automatically when the app starts", value=s["autostart"], key="mcp_auto")
        if auto != s["autostart"]:
            lab_server.set_autostart(auto)
            st.rerun()
        with st.expander("How to connect an AI agent"):
            url = f"http://{_host()}:{s['port']}/mcp"
            tok = lab_server.token()
            st.markdown("Use this from a device in your Tailscale network. Keep the token private.")
            st.text_input("Address", url, disabled=True, key="mcp_url")
            st.text_input("Token", tok, type="password", key="mcp_tok")
            st.markdown("Claude Code on your PC:")
            st.code(f'claude mcp add --transport http trading-lab {url} --header "Authorization: Bearer {tok}"',
                    language="bash")
            import os
            if os.environ.get("LAB_MCP_TOKEN"):
                st.caption("The token comes from LAB_MCP_TOKEN in .env; change it there.")
            elif st.button("Make a new token", help="Agents using the old token lose access. Restarts the server if it's on."):
                lab_server.token(renew=True)
                if s["running"]:
                    lab_server.stop()
                    lab_server.start(s["port"])
                st.rerun()
            log = lab_server.log_tail()
            if log:
                st.caption("Server log")
                st.code(log)


class _AllOpen:
    """Stand-in for tab.open on older Streamlit versions, where every tab is drawn."""
    def __init__(self, tab):
        self.tab, self.open = tab, True

    def __enter__(self):
        return self.tab.__enter__()

    def __exit__(self, *a):
        return self.tab.__exit__(*a)


def _tabs(labels: list[str]):
    """Tabs where only the open one is built. The lab's tabs read journals, drafts and gatekeeper
    cards; building all seven on every click made the page slow on the NAS."""
    try:
        return st.tabs(labels, key="lab_tab", on_change="rerun")
    except TypeError:  # Streamlit before lazy tabs
        return [_AllOpen(t) for t in st.tabs(labels)]


def render(cfg: dict) -> None:
    page_header("Lab", "Where AI agents invent and test strategies. Only those that pass the gate reach the library; "
                       "only you put one on the paper account.")
    st_ = lab.settings(cfg)
    exp = lab.experiments()
    hold = lab.holdout_log()
    today = datetime.now().strftime("%Y-%m-%d")
    crystal = _crystallized()
    drafts = lab.draft_names()
    c = st.columns(4)
    c[0].metric("Drafts", sum(len(lab.draft_versions(n)) for n in drafts), help="Versions in lab/drafts/")
    runs_today = 0
    if not exp.empty and "runs" in exp:
        runs_today = int(exp.loc[exp["date"].astype(str).str[:10] == today, "runs"].fillna(1).sum())
    c[1].metric("Backtests today", runs_today, help=f"Budget: {st_['daily_backtest_budget']} per agent per day")
    c[2].metric("Holdout looks", len(hold), help=f"Each recipe gets one; each family at most {st_['max_holdout_attempts']}")
    c[3].metric("Crystallized", len(crystal))

    connection_box()

    tab_l, tab_c, tab_d, tab_j, tab_h, tab_g, tab_s = _tabs(
        ["Live", "Candidates", "Drafts", "Journal", "Holdout log", "Gatekeeper", "Setup"])

    with tab_l:
        if tab_l.open:
            live_feed()

    with tab_c:
        if tab_c.open:
            if not crystal:
                st.info("Nothing crystallized yet. Strategies appear here once they pass every gate check, "
                        "including the locked holdout years.")
            paper_ref = str(cfg.get("ibkr", {}).get("strategy", ""))
            for n, spec in enumerate(crystal):
                k = spec["crystallized"]
                with st.container(border=True):
                    st.markdown(f"**{library.label(spec['ref'])}** · by {k.get('agent')} on {k.get('date')} · "
                                f"data: {k.get('data')}" + (" · **on paper now**" if spec["ref"] == paper_ref else ""))
                    if k.get("headline") or spec.get("notes"):
                        st.caption(k.get("headline") or spec["notes"])
                    brief = library.ROOT / spec["name"] / f"v{spec['version']:03d}_brief.md"
                    if brief.exists():
                        text = brief.read_text(encoding="utf-8")
                        with st.expander("Strategy brief: what the agent found and why", expanded=n == 0):
                            st.markdown(text)
                        st.download_button("Download the brief", text, file_name=brief.name, mime="text/markdown",
                                           key=f"brief_{spec['ref']}")
                    st.dataframe(pd.DataFrame([{"check": a, "result": b} for a, b in (k.get("checks") or {}).items()]),
                                 hide_index=True, width="stretch")
                    card = library.ROOT / spec["name"] / f"v{spec['version']:03d}_report.md"
                    with st.expander("Technical report card"):
                        st.code(yaml.safe_dump(dict(params=library.plain_params(spec["params"]), recipe=spec.get("recipe")),
                                               sort_keys=False, allow_unicode=True), language="yaml")
                        if card.exists():
                            st.markdown(card.read_text(encoding="utf-8"))
                    if k.get("data") == "demo":
                        st.warning("Crystallized on demo (random) data, only for testing the lab.")
                    elif spec["ref"] != paper_ref and library.instrument_mismatch(spec, cfg["instruments"]):
                        st.info(library.instrument_mismatch(spec, cfg["instruments"]))
                    elif spec["ref"] != paper_ref:
                        if st.button("Put on the paper account", key=f"paper_{spec['ref']}",
                                     help="Sets this version as the paper bot's strategy. The paper bot's on/off switch "
                                          "and its other settings stay as they are."):
                            save_config({**cfg, "ibkr": {**cfg.get("ibkr", {}), "strategy": spec["ref"]}})
                            st.success(f"The paper bot now trades {library.label(spec['ref'])}.")
                            st.rerun()

    with tab_d:
        if tab_d.open:
            listing = lab.list_all()["drafts"]
            if not listing:
                st.info("No drafts yet. Agents create them with `python lab.py draft` or the MCP tool draft_strategy.")
            else:
                df = pd.DataFrame(listing)
                df["params"] = df["params"].astype(str)
                st.dataframe(df.iloc[::-1], hide_index=True, width="stretch")
                ref = st.selectbox("Show a draft", [r["ref"] for r in listing][::-1])
                spec = lab.load(ref)
                st.code(yaml.safe_dump({k: v for k, v in spec.items() if k not in ("ref",)} | {"params": library.plain_params(spec["params"])},
                                       sort_keys=False, allow_unicode=True), language="yaml")

    with tab_j:
        if tab_j.open:
            entries = lab.read_journal(200)
            if not entries:
                st.info("No journal entries yet.")
            for e in reversed(entries):
                st.markdown(f"**{e['date']}** · {e['agent']}" + (f" · `{e['ref']}`" if e.get("ref") else ""))
                st.write(e["text"])

    with tab_h:
        if tab_h.open:
            if hold.empty:
                st.info("The locked holdout hasn't been used yet.")
            else:
                st.dataframe(hold.iloc[::-1], hide_index=True, width="stretch")

    with tab_g:
        if tab_g.open:
            gatekeeper_tab(cfg)

    with tab_s:
        if tab_s.open:
            st.caption(f"Agents see instruments as ASSET_1, ASSET_2, ... (blind mode: {'on' if st_['blind_agents'] else 'off'}). "
                       f"{st_['embargo_months']} months between the research years and the locked holdout are left unused.")
            lab_list = (cfg.get("lab") or {}).get("instruments")
            st.markdown("**Instruments the lab tests on**")
            if lab_list:
                st.dataframe(pd.DataFrame([{"name": i["name"], "ticker": i["yahoo"], "kind": i["kind"]} for i in lab_list]),
                             hide_index=True, width="stretch")
                st.caption("Separate from the paper bot's list (Settings page).")
            else:
                st.caption("The lab uses the paper bot's list. A separate research list keeps the paper bot unchanged.")
                st.dataframe(pd.DataFrame([{"name": i["name"], "ticker": i["yahoo"], "kind": i["kind"]}
                                           for i in lab.SUGGESTED_INSTRUMENTS]), hide_index=True, width="stretch")
                if st.button("Use these six funds for the lab"):
                    save_config({**cfg, "lab": {**(cfg.get("lab") or {}), "instruments": lab.SUGGESTED_INSTRUMENTS}})
                    st.success("Saved. The lab now tests on these funds.")
                    st.rerun()
            st.markdown(
                "**Rules** (config.yaml, `lab:`): the last "
                f"{st_['holdout_years']} years are locked; {st_['daily_backtest_budget']} backtests per agent per day; "
                "see docs/LAB.md for the gate.")
            st.markdown("**Real data for cloud agents.** Claude's cloud sandbox can't download from Yahoo. "
                        "Download this snapshot of the app's price cache and upload it to the project, "
                        "and agents there can test on the same prices.")
            cache = sorted(Path("data_cache").glob("*.csv"))
            if not cache:
                st.caption("The price cache is empty: run a backtest on real data first.")
            elif st.button("Make data snapshot"):
                path = lab.make_snapshot()
                st.session_state["lab_snapshot"] = str(path)
            snap = st.session_state.get("lab_snapshot")
            if snap and Path(snap).exists():
                st.download_button("Download lab_data_snapshot.zip", Path(snap).read_bytes(),
                                   file_name="lab_data_snapshot.zip", mime="application/zip")


def gatekeeper_tab(cfg: dict) -> None:
    """The gatekeeper in shadow mode: daily situation cards, the rule decision and, when set
    up, the local AI model's opinion. Nothing here is acted on."""
    from tradebot import gatekeeper, gatekeeper_model
    gk = gatekeeper.settings(cfg)
    gm = gatekeeper_model.settings(cfg)
    st.markdown("**Gatekeeper (shadow mode)**: every weekday at "
                f"{gk['time']} the scheduler writes down the situation for the paper strategy, what simple "
                "rules would decide (go ahead, hold new buys, alert you, re-check the strategy) and, once it is "
                "set up, what the AI model on your PC thinks. Nothing is acted on: this is the record an AI "
                "gatekeeper has to beat before it gets any say.")
    if st.button("Make today's card now", help="Downloads fresh prices and logs a card for the paper strategy "
                                               "(and asks the model, if it is switched on)."):
        with st.spinner("Building today's card..."):
            try:
                gatekeeper.shadow_day(cfg)
            except Exception as e:  # noqa: BLE001
                st.error(f"Couldn't build the card: {type(e).__name__}: {e}")
    if not gm["enabled"]:
        st.caption("AI model: off, so the model columns stay empty. Set it up under *AI model on your PC* below.")
    rows = gatekeeper.recent(60)
    if not rows:
        st.info("No cards yet. They appear after the scheduler's first morning run, or press the button.")
    else:
        def model_cell(r, key):
            m = r["deciders"].get("model")
            if not m:
                return "off" if key == "action" else "the model was switched off when this card was made"
            if "error" in m:
                return "error" if key == "action" else m["error"]
            return m["action"] if key == "action" else f"{m['reason']} ({m['confidence']:.0%})"
        st.dataframe(pd.DataFrame([dict(
            date=r["card"]["date"], strategy=r["card"].get("strategy"), rules=r["deciders"]["rules"]["action"],
            rules_why="; ".join(r["deciders"]["rules"]["reasons"]),
            model=model_cell(r, "action"), model_why=model_cell(r, "why"),
            planned_buys=r["card"]["book"]["planned_buys"], planned_sells=r["card"]["book"]["planned_sells"])
            for r in rows]), hide_index=True, width="stretch")
        latest = json.dumps(rows[0]["card"], indent=2, ensure_ascii=False, default=str)
        d1, d2 = st.columns(2)
        d1.download_button("Download latest card", latest, file_name=f"gatekeeper_card_{rows[0]['card']['date']}.json",
                           mime="application/json", width="stretch")
        d2.download_button("Download all cards", json.dumps(rows[::-1], indent=2, ensure_ascii=False, default=str),
                           file_name="gatekeeper_cards.json", mime="application/json", width="stretch",
                           help="Every logged card with the rules' and the model's decisions, oldest first.")
        with st.expander("Latest card in full (copy button at the top right)"):
            st.code(latest, language="json", wrap_lines=True)

    with st.expander("AI model on your PC (LM Studio or Ollama)", expanded=not gm["enabled"]):
        st.caption("See docs/GATEKEEPER.md for the one-time setup on the PC. The model only gives its opinion; "
                   "it can't place or stop orders.")
        kinds = ["lmstudio", "ollama"]
        kind = st.radio("Runs in", kinds, index=kinds.index(gm["provider"]), horizontal=True,
                        format_func=lambda k: {"lmstudio": "LM Studio", "ollama": "Ollama"}[k])
        same = kind == gm["provider"]
        c1, c2 = st.columns(2)
        url = c1.text_input("Address", gm["url"] if same else ("http://my-pc:1234" if kind == "lmstudio" else "http://my-pc:11434"),
                            help="Your PC's Tailscale name or home-network address: port 1234 for LM Studio, "
                                 "11434 for Ollama, e.g. http://my-pc:1234")
        name = c2.text_input("Model", gm["name"] if same else ("qwen/qwen3.5-9b" if kind == "lmstudio" else "qwen3.5:9b"),
                             help="LM Studio: qwen/qwen3.5-9b (or qwen/qwen3.5-4b). Ollama: qwen3.5:9b (or qwen3.5:4b).")
        api_key = ""
        if kind == "lmstudio":
            api_key = st.text_input("LM Studio API token (only if you switched on authentication)", gm["api_key"],
                                    type="password")
        enabled = st.toggle("Ask the model every morning", gm["enabled"])
        b1, b2 = st.columns(2)
        if b1.button("Save model settings"):
            g = dict(cfg.get("gatekeeper") or {})
            g["model"] = {**(g.get("model") or {}), "provider": kind, "url": url.strip(), "name": name.strip(),
                          "api_key": api_key.strip(), "enabled": bool(enabled)}
            save_config({**cfg, "gatekeeper": g})
            st.success("Saved.")
            st.rerun()
        if b2.button("Test the connection"):
            res = gatekeeper_model.check({**cfg, "gatekeeper": {"model": {
                **gm, "provider": kind, "url": url.strip(), "name": name.strip(), "api_key": api_key.strip()}}})
            (st.success if res["ok"] else st.error)(res["message"])

        replay = gatekeeper_model.latest_replay()
        st.markdown("**Score the model on past weeks**")
        st.caption("Asks the model about 40 past weeks it has never seen the outcome of and compares what its "
                   "choices would have earned with always going ahead and with the rules. Takes a few minutes.")
        if st.button("Score the model", disabled=not gm["enabled"],
                     help="Switch the model on and save first." if not gm["enabled"] else None):
            bar = st.progress(0.0, "Asking the model...")
            try:
                if replay is None:
                    bar.progress(0.0, "Replaying past years for the paper strategy first...")
                    data = lab.Data(cfg)
                    gatekeeper.run_replay(cfg, [str(cfg["ibkr"]["strategy"])], data)
                    replay = gatekeeper_model.latest_replay()
                rows_ = [json.loads(x) for x in replay.read_text(encoding="utf-8").splitlines() if x.strip()]
                res = gatekeeper_model.evaluate(cfg, rows_, 40,
                                                progress=lambda k, n: bar.progress(k / n, f"Week {k} of {n}"))
                if res.get("error"):
                    st.error(res["error"])
                else:
                    p = res["avg_return_per_decision_pct"]
                    st.dataframe(pd.DataFrame([{"policy": k.replace("_", " "), "avg return per decision %": v}
                                               for k, v in p.items()]), hide_index=True)
                    st.caption(f"{res['valid']} of {res['asked']} answers valid, weeks {res['weeks']}. "
                               f"The model chose: {res['model_actions']}. {res['note']}")
            except Exception as e:  # noqa: BLE001
                st.error(f"Couldn't score the model: {type(e).__name__}: {e}")
        n_rep = len(sorted(gatekeeper.LAB_ROOT.glob("replay_*.jsonl"))) if gatekeeper.LAB_ROOT.exists() else 0
        st.caption(f"Replay datasets in the lab: {n_rep}. Agents make more with "
                   "`python lab.py gatekeeper-replay <strategies>` or the MCP tool gatekeeper_replay.")

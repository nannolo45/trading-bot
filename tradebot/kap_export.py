"""Yearly realised gains and losses, dividends and withholding tax for the German
tax return (Anlage KAP and KAP-INV).

IBKR doesn't withhold German tax, so you declare this income yourself. This module
turns either
  - an IBKR Flex Query (XML; downloaded with a token, or uploaded by hand), or
  - the simulated trades of a backtest (tax_lots_*.csv),
into a per-year summary laid out by the lines of the form.

Rules used (check them against the current year's form and guidance):
- Every buy and sell is converted to EUR at that day's rate (IBKR's fxRateToBase),
  so currency gains are part of the result, as German tax law expects.
- Fees count as part of cost and proceeds. Lots are matched first-in, first-out.
- Shares and other securities go to Anlage KAP. Funds and ETFs go to Anlage KAP-INV,
  with amounts *before* the partial exemption (the tax office applies it).
- Foreign withholding tax that can be credited goes to line 41 (US dividends: at
  most 15% with a W-8BEN).

Line numbers change between years, so they live in LINES below, by tax year.
This is a help for filling in the form, not tax advice.
"""
from __future__ import annotations

import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict, deque

import pandas as pd

# Anlage KAP line numbers by tax year (source: VZ 2025 form guidance; update yearly).
LINES = {
    2025: {"foreign_total": 19, "share_gains": 20, "other_losses": 22, "share_losses": 23, "withholding": 41},
}
FLEX_BASE = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService"


def lines_for(year: int) -> dict:
    known = sorted(LINES)
    return LINES[max([y for y in known if y <= year], default=known[0])]


# ------------------------------------------------------------------ Flex ---
def fetch_flex(token: str, query_id: str, retries: int = 10, wait: float = 5.0, _get=None) -> str:
    """Download a Flex Query statement (two steps: request, then fetch when ready)."""
    get = _get or (lambda url: urllib.request.urlopen(url, timeout=30).read().decode("utf-8"))
    q = urllib.parse.urlencode({"t": token, "q": query_id, "v": 3})
    resp = ET.fromstring(get(f"{FLEX_BASE}/SendRequest?{q}"))
    if resp.findtext("Status") != "Success":
        raise RuntimeError(f"Flex request failed: {resp.findtext('ErrorMessage')}")
    ref = resp.findtext("ReferenceCode")
    for _ in range(retries):
        body = get(f"{FLEX_BASE}/GetStatement?" + urllib.parse.urlencode({"t": token, "q": ref, "v": 3}))
        if "<FlexQueryResponse" in body:
            return body
        err = ET.fromstring(body)
        if err.findtext("ErrorCode") not in ("1019", "1018"):   # 1019: still being generated
            raise RuntimeError(f"Flex download failed: {err.findtext('ErrorMessage')}")
        time.sleep(wait)
    raise RuntimeError("Flex statement not ready; try again in a minute.")


def _date(s: str) -> pd.Timestamp:
    s = (s or "").split(";")[0].split(" ")[0]
    return pd.Timestamp(s) if "-" in s else pd.to_datetime(s, format="%Y%m%d")


def parse_flex(xml_text: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Trades and cash transactions (dividends, withholding tax, interest) from Flex XML."""
    root = ET.fromstring(xml_text)
    trades = []
    for t in root.iter("Trade"):
        a = t.attrib
        if a.get("assetCategory") not in ("STK", "FUND", None) or a.get("levelOfDetail", "EXECUTION") not in ("EXECUTION", ""):
            continue
        qty = float(a["quantity"])
        trades.append(dict(
            date=_date(a.get("tradeDate") or a.get("dateTime")), symbol=a.get("symbol"),
            description=a.get("description", ""), isin=a.get("isin", ""),
            kind="fund" if a.get("subCategory", "").upper() in ("ETF", "FUND") or a.get("assetCategory") == "FUND"
            else "stock",
            qty=qty, price=float(a["tradePrice"]), commission=abs(float(a.get("ibCommission", 0) or 0)),
            currency=a.get("currency"), fx=float(a.get("fxRateToBase", 1) or 1)))
    cash = []
    for c in root.iter("CashTransaction"):
        a = c.attrib
        if a.get("levelOfDetail", "DETAIL") not in ("DETAIL", ""):
            continue
        cash.append(dict(date=_date(a.get("dateTime") or a.get("settleDate") or a.get("reportDate")),
                         type=a.get("type"), symbol=a.get("symbol", ""), currency=a.get("currency"),
                         amount=float(a["amount"]), fx=float(a.get("fxRateToBase", 1) or 1),
                         description=a.get("description", "")))
    return (pd.DataFrame(trades).sort_values("date") if trades else pd.DataFrame(columns=["date"]),
            pd.DataFrame(cash))


def fifo_lots(trades: pd.DataFrame) -> pd.DataFrame:
    """Realised lots in EUR from a list of buys and sells (first in, first out)."""
    open_lots: dict[str, deque] = defaultdict(deque)
    out = []
    for _, t in trades.sort_values("date", kind="stable").iterrows():
        if t["qty"] > 0:
            cps = (t["qty"] * t["price"] + t["commission"]) * t["fx"] / t["qty"]
            open_lots[t["symbol"]].append([t["date"], t["qty"], cps])
            continue
        qty = -t["qty"]
        pps = (qty * t["price"] - t["commission"]) * t["fx"] / qty
        left = qty
        while left > 1e-9:
            if not open_lots[t["symbol"]]:
                raise ValueError(f"Sell of {t['symbol']} on {t['date'].date()} without a matching buy. "
                                 "Download a statement that covers the original purchase (or short sales "
                                 "are not supported).")
            lot = open_lots[t["symbol"]][0]
            take = min(left, lot[1])
            out.append(dict(instrument=t["symbol"], kind=t["kind"], buy_date=lot[0], sell_date=t["date"],
                            shares=take, cost_eur=round(take * lot[2], 2), proceeds_eur=round(take * pps, 2),
                            gain_eur=round(take * (pps - lot[2]), 2)))
            lot[1] -= take
            left -= take
            if lot[1] <= 1e-9:
                open_lots[t["symbol"]].popleft()
    return pd.DataFrame(out)


# ---------------------------------------------------------------- report ---
def report(lots: pd.DataFrame, cash: pd.DataFrame | None, year: int, fund_symbols: set | None = None) -> dict:
    """Amounts for Anlage KAP / KAP-INV for one tax year, in EUR."""
    lines = lines_for(year)
    lots = lots.copy() if lots is not None and len(lots) else pd.DataFrame(
        columns=["instrument", "kind", "sell_date", "gain_eur"])
    lots["year"] = pd.to_datetime(lots["sell_date"]).dt.year
    ly = lots[lots["year"] == year]
    is_fund = ly["kind"].isin(["fund", "equity_etf", "bond_etf"])
    shares = ly[~is_fund]
    funds = ly[is_fund]
    share_gains = shares.loc[shares["gain_eur"] > 0, "gain_eur"].sum()
    share_losses = -shares.loc[shares["gain_eur"] < 0, "gain_eur"].sum()

    div = wht = interest = fund_dist = 0.0
    fund_symbols = set(fund_symbols or ()) | set(funds["instrument"])
    if cash is not None and len(cash):
        cy = cash[pd.to_datetime(cash["date"]).dt.year == year]
        eur = cy["amount"] * cy["fx"]
        is_div = cy["type"].isin(["Dividends", "Payment In Lieu Of Dividends"])
        from_fund = cy["symbol"].isin(fund_symbols)
        div = float(eur[is_div & ~from_fund].sum())
        fund_dist = float(eur[is_div & from_fund].sum())
        wht = float(-eur[cy["type"] == "Withholding Tax"].sum())
        interest = float(eur[cy["type"].isin(["Broker Interest Received", "Bond Interest Received"])].sum())

    total = div + interest + share_gains - share_losses
    kap = {
        f"Zeile {lines['foreign_total']}: foreign capital income, net (incl. lines below)": round(total, 2),
        f"Zeile {lines['share_gains']}: of which gains from selling shares": round(share_gains, 2),
        f"Zeile {lines['other_losses']}: losses other than shares": 0.0,
        f"Zeile {lines['share_losses']}: losses from selling shares": round(share_losses, 2),
        f"Zeile {lines['withholding']}: foreign withholding tax to credit": round(wht, 2),
    }
    kap_inv = {
        "Equity funds (Aktienfonds): distributions, before partial exemption": round(fund_dist, 2),
        "Equity funds (Aktienfonds): gains/losses from sales, before partial exemption":
            round(float(funds["gain_eur"].sum()), 2),
        "Vorabpauschale (accumulating funds): not calculated, see note": None,
    }
    details = dict(dividends_shares=round(div, 2), interest=round(interest, 2),
                   fund_distributions=round(fund_dist, 2), lots=ly.drop(columns=["year"]))
    notes = [
        "Check the line numbers against this year's form: they change between years.",
        "Accumulating ETFs owe a Vorabpauschale each January, based on the Basiszins the "
        "finance ministry publishes. It isn't calculated here.",
        "Withholding tax above the treaty rate (e.g. above 15% on US dividends) can't be credited; "
        "reclaim it from the source country instead.",
        "Have the first year checked by a tax adviser.",
    ]
    return dict(year=year, kap=kap, kap_inv=kap_inv, details=details, notes=notes)


def to_frames(rep: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(summary table, lots table) ready to save as CSV."""
    rows = [dict(form="Anlage KAP", item=k, eur=v) for k, v in rep["kap"].items()] + \
           [dict(form="Anlage KAP-INV", item=k, eur=v) for k, v in rep["kap_inv"].items()]
    return pd.DataFrame(rows), rep["details"]["lots"]

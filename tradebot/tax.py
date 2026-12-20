"""German capital gains tax (Abgeltungsteuer) on realised gains, year by year.

Rules modelled (private investor, assets held privately):
- Gains are computed in EUR, with the FX rate on the buy and on the sell date.
  Fees count as part of cost and proceeds.
- Equity ETFs: 30% Teilfreistellung, so only 70% of a gain (or loss) counts.
- Share losses go into the Aktienverlusttopf and only offset share gains.
  Other losses (here: ETF losses) offset any capital income, shares included.
- Unused losses carry forward to later years.
- The Sparer-Pauschbetrag is applied once per year.
- Tax = 25% Abgeltungsteuer + 5.5% Soli on it (+ church tax if set), i.e. 26.375%
  without church tax. With church tax the base rate is reduced (§32d EStG).

- Bond ETFs (kind bond_etf): no Teilfreistellung, other loss pot.
- Physically backed gold notes such as Xetra-Gold (kind gold_etc): tax-free when
  held more than a year. Sold within a year, the gain is a private sale (§23 EStG,
  taxed at your personal rate with a €1,000 Freigrenze); here it is approximated
  as capital income in the other loss pot.

Not modelled (see README): dividends paid out and US withholding tax (prices are
dividend-adjusted, so dividends show up as price gains), Vorabpauschale on
accumulating ETFs, losses from other accounts, and joint filing for couples.
"""
from __future__ import annotations

import pandas as pd


def effective_rate(tax_cfg: dict) -> float:
    k = tax_cfg.get("church_tax", 0.0)
    base = tax_cfg["rate"] / (1 + tax_cfg["rate"] * k)   # §32d: 25% / (1 + 0.25*k)
    return base * (1 + tax_cfg["soli"] + k)


def yearly_tax(lots: pd.DataFrame, tax_cfg: dict, years: list[int] | None = None) -> pd.DataFrame:
    exempt = tax_cfg.get("partial_exemption", {})
    rate = effective_rate(tax_cfg)
    allowance = tax_cfg["allowance_eur"]

    if lots is None or lots.empty:
        lots = pd.DataFrame(columns=["sell_date", "kind", "gain_eur"])
    lots = lots.copy()
    lots["year"] = pd.to_datetime(lots["sell_date"]).dt.year
    def taxable(r):
        if r["kind"] == "gold_etc" and "buy_date" in r and pd.notna(r["buy_date"]) and \
                pd.Timestamp(r["sell_date"]) - pd.Timestamp(r["buy_date"]) > pd.Timedelta(days=365):
            return 0.0   # held more than a year: tax-free
        return r["gain_eur"] * (1 - exempt.get(r["kind"], 0.0))

    lots["taxable_gain"] = lots.apply(taxable, axis=1) if len(lots) else []
    all_years = sorted(set(years or []) | set(lots["year"].unique()))

    carry_stock = 0.0   # Aktienverlusttopf (<= 0)
    carry_other = 0.0   # allgemeiner Verlusttopf (<= 0)
    rows = []
    for y in all_years:
        ly = lots[lots["year"] == y]
        is_stock = ly["kind"] == "stock"
        stock_gains = ly.loc[is_stock & (ly["taxable_gain"] > 0), "taxable_gain"].sum()
        stock_losses = ly.loc[is_stock & (ly["taxable_gain"] < 0), "taxable_gain"].sum()
        other = ly.loc[~is_stock, "taxable_gain"].sum()

        stock_net = stock_gains + stock_losses + carry_stock
        carry_stock = min(stock_net, 0.0)
        stock_net = max(stock_net, 0.0)

        total = stock_net + other + carry_other
        carry_other = min(total, 0.0)
        total = max(total, 0.0)

        used_allowance = min(total, allowance)
        taxable = total - used_allowance
        rows.append(dict(
            year=y,
            share_gains=round(stock_gains, 2),
            share_losses=round(stock_losses, 2),
            etf_and_other_after_exemption=round(other, 2),
            allowance_used=round(used_allowance, 2),
            taxable=round(taxable, 2),
            tax=round(taxable * rate, 2),
            share_loss_carryforward=round(carry_stock, 2),
            other_loss_carryforward=round(carry_other, 2),
        ))
    return pd.DataFrame(rows)

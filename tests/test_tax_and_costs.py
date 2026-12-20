import pandas as pd
import pytest

from tradebot.costs import commission, fx_fee_usd
from tradebot.tax import effective_rate, yearly_tax

TAX = {"rate": 0.25, "soli": 0.055, "church_tax": 0.0, "allowance_eur": 1000,
       "partial_exemption": {"equity_etf": 0.30}}
COSTS = {"XETRA": {"pct": 0.0005, "min": 3.0, "max": 99.0},
         "US": {"per_share": 0.005, "min": 1.0, "max_pct": 0.01},
         "fx": {"pct": 0.00002, "min_usd": 2.0}, "slippage_bps": 5}


def lots(*rows):
    return pd.DataFrame([dict(sell_date=d, kind=k, gain_eur=g) for d, k, g in rows])


def test_rates():
    assert effective_rate(TAX) == pytest.approx(0.26375)
    assert effective_rate({**TAX, "church_tax": 0.09}) == pytest.approx(0.27995, abs=1e-4)


def test_allowance_and_rate():
    t = yearly_tax(lots(("2024-05-01", "stock", 3000)), TAX)
    assert t.loc[0, "taxable"] == 2000
    assert t.loc[0, "tax"] == pytest.approx(527.5)


def test_share_losses_do_not_offset_etf_gains_but_carry_forward():
    t = yearly_tax(lots(("2024-05-01", "stock", -2000), ("2024-06-01", "equity_etf", 3000),
                        ("2025-03-01", "stock", 5000)), TAX)
    y24, y25 = t.iloc[0], t.iloc[1]
    assert y24["taxable"] == pytest.approx(3000 * 0.7 - 1000)   # ETF gain after 30% exemption
    assert y24["share_loss_carryforward"] == -2000
    assert y25["taxable"] == pytest.approx(5000 - 2000 - 1000)
    assert y25["share_loss_carryforward"] == 0


def test_etf_losses_offset_share_gains():
    t = yearly_tax(lots(("2024-05-01", "stock", 4000), ("2024-06-01", "equity_etf", -1000)), TAX)
    assert t.loc[0, "taxable"] == pytest.approx(4000 - 700 - 1000)


def test_ibkr_fees():
    assert commission("XETRA", 10, 100, COSTS) == 3.0           # minimum
    assert commission("XETRA", 100, 100, COSTS) == 5.0          # 0.05% of 10,000
    assert commission("XETRA", 10_000, 100, COSTS) == 99.0      # cap
    assert commission("US", 10, 150, COSTS) == 1.0              # minimum
    assert commission("US", 1000, 50, COSTS) == 5.0             # per share
    assert fx_fee_usd(5000, COSTS) == 2.0

import pytest

from tradebot import kap_export as k

FLEX = """<FlexQueryResponse queryName="tax" type="AF"><FlexStatements count="1"><FlexStatement accountId="DU1">
<Trades>
 <Trade assetCategory="STK" subCategory="COMMON" symbol="AAPL" currency="USD" fxRateToBase="0.9"
        tradeDate="20250110" quantity="10" tradePrice="100" ibCommission="-1" />
 <Trade assetCategory="STK" subCategory="COMMON" symbol="AAPL" currency="USD" fxRateToBase="0.8"
        tradeDate="20250301" quantity="10" tradePrice="110" ibCommission="-1" />
 <Trade assetCategory="STK" subCategory="COMMON" symbol="AAPL" currency="USD" fxRateToBase="0.95"
        tradeDate="20250601" quantity="-15" tradePrice="120" ibCommission="-1.5" />
 <Trade assetCategory="STK" subCategory="COMMON" symbol="SAP" currency="EUR" fxRateToBase="1"
        tradeDate="20250115" quantity="5" tradePrice="200" ibCommission="-3" />
 <Trade assetCategory="STK" subCategory="COMMON" symbol="SAP" currency="EUR" fxRateToBase="1"
        tradeDate="20251015" quantity="-5" tradePrice="180" ibCommission="-3" />
 <Trade assetCategory="STK" subCategory="ETF" symbol="SXR8" currency="EUR" fxRateToBase="1"
        tradeDate="20250115" quantity="2" tradePrice="500" ibCommission="-3" />
 <Trade assetCategory="STK" subCategory="ETF" symbol="SXR8" currency="EUR" fxRateToBase="1"
        tradeDate="20251201" quantity="-2" tradePrice="550" ibCommission="-3" />
</Trades>
<CashTransactions>
 <CashTransaction type="Dividends" symbol="AAPL" currency="USD" fxRateToBase="0.9" amount="20" dateTime="20250515" />
 <CashTransaction type="Withholding Tax" symbol="AAPL" currency="USD" fxRateToBase="0.9" amount="-3" dateTime="20250515" />
 <CashTransaction type="Broker Interest Received" symbol="" currency="EUR" fxRateToBase="1" amount="12.5" dateTime="20250603" />
</CashTransactions>
</FlexStatement></FlexStatements></FlexQueryResponse>"""


def test_flex_to_kap_hand_checked():
    trades, cash = k.parse_flex(FLEX)
    lots = k.fifo_lots(trades)
    # AAPL FIFO: 10 from lot 1 + 5 from lot 2
    aapl = lots[lots["instrument"] == "AAPL"]
    assert list(aapl["shares"]) == [10, 5]
    pps = (15 * 120 - 1.5) * 0.95 / 15                      # EUR per share sold
    lot1 = (10 * 100 + 1) * 0.9 / 10
    lot2 = (10 * 110 + 1) * 0.8 / 10
    assert aapl["gain_eur"].sum() == pytest.approx(10 * (pps - lot1) + 5 * (pps - lot2), abs=0.02)
    rep = k.report(lots, cash, 2025)
    kap = rep["kap"]
    share_gain = 10 * (pps - lot1) + 5 * (pps - lot2)
    sap_loss = (1003) - (897)                                # cost 5*200+3, proceeds 5*180-3
    assert kap["Zeile 20: of which gains from selling shares"] == pytest.approx(share_gain, abs=0.05)
    assert kap["Zeile 23: losses from selling shares"] == pytest.approx(sap_loss, abs=0.01)
    assert kap["Zeile 41: foreign withholding tax to credit"] == pytest.approx(2.7)
    total = 20 * 0.9 + 12.5 + share_gain - sap_loss
    assert kap["Zeile 19: foreign capital income, net (incl. lines below)"] == pytest.approx(total, abs=0.05)
    etf = rep["kap_inv"]["Equity funds (Aktienfonds): gains/losses from sales, before partial exemption"]
    assert etf == pytest.approx((2 * 550 - 3) - (2 * 500 + 3))
    summary, lots_out = k.to_frames(rep)
    assert len(summary) == 8 and len(lots_out) == 4


def test_sell_without_buy_is_reported():
    trades, _ = k.parse_flex(FLEX.replace('quantity="10" tradePrice="100"', 'quantity="1" tradePrice="100"'))
    with pytest.raises(ValueError, match="without a matching buy"):
        k.fifo_lots(trades)


def test_fetch_flex_waits_until_ready():
    calls = []
    answers = iter(["<FlexStatementResponse><Status>Success</Status><ReferenceCode>R1</ReferenceCode></FlexStatementResponse>",
                    "<FlexStatementResponse><Status>Warn</Status><ErrorCode>1019</ErrorCode></FlexStatementResponse>",
                    FLEX])
    def get(url):
        calls.append(url)
        return next(answers)
    xml = k.fetch_flex("TOKEN", "123", wait=0, _get=get)
    assert "<FlexQueryResponse" in xml and "SendRequest" in calls[0] and "q=R1" in calls[-1]


def test_backtest_lots_work_too():
    import pandas as pd
    lots = pd.DataFrame([dict(instrument="SAP", kind="stock", sell_date="2025-05-01", gain_eur=100.0),
                         dict(instrument="SXR8", kind="equity_etf", sell_date="2025-06-01", gain_eur=-50.0)])
    rep = k.report(lots, None, 2025)
    assert rep["kap"]["Zeile 20: of which gains from selling shares"] == 100
    assert rep["kap_inv"]["Equity funds (Aktienfonds): gains/losses from sales, before partial exemption"] == -50

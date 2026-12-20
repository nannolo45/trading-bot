"""Trading costs modelled on IBKR Fixed pricing. Amounts are in the trade's currency."""
import math


def commission(venue: str, shares: float, price: float, costs: dict) -> float:
    value = shares * price
    if venue == "XETRA":
        c = costs["XETRA"]
        return min(max(value * c["pct"], c["min"]), c["max"])
    if venue == "US":
        c = costs["US"]
        return min(max(shares * c["per_share"], c["min"]), value * c["max_pct"])
    raise ValueError(f"Unknown venue {venue}")


def fx_fee_usd(amount_usd: float, costs: dict) -> float:
    c = costs["fx"]
    return max(amount_usd * c["pct"], c["min_usd"])


def fill_price(price: float, side: str, costs: dict) -> float:
    slip = costs["slippage_bps"] / 10_000
    return price * (1 + slip) if side == "BUY" else price * (1 - slip)


def affordable_shares(cash_ccy: float, price: float, venue: str, costs: dict) -> int:
    """Whole shares you can buy with cash (in the trade currency) after fees."""
    shares = math.floor(cash_ccy / price)
    while shares > 0:
        total = shares * price + commission(venue, shares, price, costs)
        if venue == "US":
            total += fx_fee_usd(shares * price, costs)
        if total <= cash_ccy:
            return shares
        shares -= 1
    return 0

"""All thresholds apply to unrounded numbers. Research labels never place trades."""

from datetime import date, datetime, timezone
from math import isfinite
from statistics import mean, median

from .feed import stamp
from .market import distance

STRONG = "Strong Buy Candidate"
BUY = "Buy Candidate"
ACC = "Accumulation Watch"
WATCH = "Watchlist"
WAIT = "Wait"
AVOID = "Avoid for Now"
NA = "Insufficient Data"
EXCLUDED = "Outside screen"
LABELS = (STRONG, BUY, ACC, WATCH, WAIT, AVOID, NA, EXCLUDED)
LIMITS = (35, 20, 20, 10, 10, 5)


def valuation_band(mos):
    for boundary, points, label in [
        (40, 35, "Deeply undervalued"),
        (30, 32, "Significantly undervalued"),
        (20, 28, "Undervalued"),
        (10, 22, "Moderately undervalued"),
        (5, 17, "Slightly undervalued"),
        (-5, 12, "Fairly valued"),
        (-20, 6, "Overvalued"),
        (-float("inf"), 0, "Significantly overvalued"),
    ]:
        if mos >= boundary:
            return points, label
    raise ValueError("invalid margin of safety")


def classify(score, mos, health, quality, trend, earnings, width, risk, flags=(), alerts=()):
    if flags:
        return AVOID, ", ".join(flags)
    if health < 10 or quality < 10:
        return AVOID, "Weak financial health or business quality"
    if earnings is None:
        return WAIT, "Next earnings date unavailable"
    if earnings <= 3:
        return WAIT, "Wait for earnings within three sessions"
    if mos < -20:
        return WAIT, "Price exceeds the base estimate by over 20%"
    if score < 55:
        return WAIT, "Score below 55"
    if health < 14 or quality < 12:
        return WATCH, "Needs health ≥14 and quality ≥12"
    if width > 0.6 or risk < 2 or alerts:
        return WATCH, ", ".join(alerts) or (
            "Wide valuation range" if width > 0.6 else "Elevated risk"
        )
    if mos < 20:
        return WATCH, "Needs a 20% margin of safety"
    favorable = trend in ("Strong bullish", "Bullish", "Recovering")
    if score >= 75 and favorable:
        if score >= 85 and mos >= 30:
            return STRONG, "At least 30% discount, strong fundamentals and favorable trend"
        return BUY, "At least 20% discount, financial checks passed and favorable trend"
    if score >= 65 and not favorable:
        return ACC, "Discount qualifies. Wait for a bullish or recovering trend"
    return WATCH, "Needs 75 points and favorable trend for entry review"


def grade(high, ok, weight):
    return weight if high else weight / 2 if ok else 0


def fundamental(rows, info):
    a, b, c, d = rows[:4]
    debt = a["Total Debt"]
    eq = a["Stockholders Equity"]
    interest = abs(a["Interest Expense"])
    oi = a["Operating Income"]
    tax = a["Tax Rate For Calcs"]
    if (
        not 0 <= tax <= 0.5
        or debt < 0
        or min(
            eq,
            b["Stockholders Equity"],
            a["Current Liabilities"],
            a["Invested Capital"],
            b["Invested Capital"],
            info["ebitda"],
            a["Diluted Average Shares"],
        )
        <= 0
    ):
        raise ValueError("invalid tax, equity, liquidity or earnings denominator")
    de = debt / eq
    cr = a["Current Assets"] / a["Current Liabilities"]
    cover = oi / interest if interest else None
    good = sum(y["Free Cash Flow"] > 0 for y in rows[:3])
    leverage = (info["totalDebt"] - info["totalCash"]) / info["ebitda"]
    health = (
        grade(de < 0.5, de <= 1, 4)
        + grade(cr >= 1.5, cr >= 1, 3)
        + grade(cover is None or cover >= 8, cover is None or cover >= 3, 4)
        + grade(good == 3, good == 2, 5)
        + grade(leverage < 1.5, leverage <= 3, 4)
    )
    rev = (a["Total Revenue"] / d["Total Revenue"]) ** (1 / 3) - 1
    eps = (
        (a["Diluted EPS"] / d["Diluted EPS"]) ** (1 / 3) - 1
        if min(a["Diluted EPS"], d["Diluted EPS"]) > 0
        else None
    )
    roe = a["Net Income"] / mean([eq, b["Stockholders Equity"]])
    roic = oi * (1 - tax) / mean([a["Invested Capital"], b["Invested Capital"]])
    margin = oi / a["Total Revenue"] - mean(
        y["Operating Income"] / y["Total Revenue"] for y in [b, c, d]
    )
    quality = (
        grade(rev >= 0.10, rev >= 0.03, 4)
        + (grade(eps >= 0.10, eps >= 0.03, 4) if eps is not None else 0)
        + grade(roe >= 0.15, roe >= 0.10, 3)
        + grade(roic >= 0.15, roic >= 0.08, 5)
        + grade(margin > 0.01, margin >= -0.01, 4)
    )
    flags = []
    alerts = []
    if good <= 1:
        flags.append("Persistent negative or zero free cash flow")
    if (cover is not None and cover < 1.5) or (cr < 0.65 and leverage > 3):
        flags.append("Debt servicing or liquidity stress")
    if a["Diluted Average Shares"] > 1.15 * b["Diluted Average Shares"]:
        flags.append("Diluted share count rose over 15%")
    if info.get("earningsGrowth", 0) < -0.35 and info.get("revenueGrowth", 0) < 0:
        flags.append("Earnings and revenue deteriorating")
    if info.get("freeCashflow", 0) < 0 or a["Free Cash Flow"] <= 0:
        alerts.append("Review negative cash flow")
    if eps is None:
        alerts.append("EPS growth needs manual review")
    return dict(
        health=health,
        quality=quality,
        de=de,
        current=cr,
        coverage=cover,
        fcf_years=good,
        leverage=leverage,
        revenue=rev,
        eps=eps,
        roe=roe,
        roic=roic,
        margin=margin,
        flags=flags,
        alerts=alerts,
    )


def earnings_date(seconds):
    # Some calendars use midnight UTC to encode a date with no time of day.
    return (
        datetime.fromtimestamp(seconds, timezone.utc).date().isoformat()
        if seconds % 86400 == 0
        else stamp(seconds)
    )


def risk_metrics(day, info, atr, width):
    beta = info["beta"]
    future = [
        earnings_date(info[k])
        for k in ("earningsTimestampStart", "earningsTimestamp", "earningsTimestampEnd")
        if info.get(k) and earnings_date(info[k]) >= day
    ]
    when = min(future, default=None)
    sessions = distance(day, when)
    if sessions is not None and sessions > 100:
        sessions = when = None
    risk = sum(
        [
            grade(beta < 1, beta <= 1.5, 1.25),
            grade(atr < 0.02, atr <= 0.04, 1.25),
            grade((sessions or 0) > 10, (sessions or 0) > 3, 1.25),
            grade(width <= 0.30, width <= 0.60, 1.25),
        ]
    )
    return dict(
        earnings=sessions,
        earnings_day=when,
        risk=risk,
        beta=beta,
        estimate=info.get("isEarningsDateEstimate", True),
    )


def dcf(cash, growth, wacc, net_claims, shares, terminal=0.025):
    if wacc <= terminal or shares <= 0 or cash <= 0:
        raise ValueError("invalid DCF assumptions")
    ratio = (1 + growth) / (1 + wacc)
    pv = cash * sum(ratio**i for i in range(1, 6))
    residual = cash * ratio**5 * (1 + terminal) / (wacc - terminal)
    return (pv + residual - net_claims) / shares


def valuation(record, rows, f, peers, rf, p):
    info = record["info"]
    if not 0 < rf < 0.15 or not 0 < info["beta"] < 5:
        raise ValueError("unreliable risk inputs")
    a = rows[0]
    tax = a["Tax Rate For Calcs"]
    debt = info["totalDebt"]
    cap = info["marketCap"]
    shares = max(
        info["sharesOutstanding"],
        info.get("impliedSharesOutstanding", 0),
        a["Diluted Average Shares"],
    )
    claims = debt - info["totalCash"] + a.get("Minority Interest", 0) + a.get("Preferred Stock", 0)
    cost = abs(a["Interest Expense"]) / a["Total Debt"] if a["Total Debt"] else rf
    cost = max(rf, min(cost, rf + 0.08))
    wacc = ((rf + 0.05 * info["beta"]) * cap + cost * (1 - tax) * debt) / (cap + debt)
    if wacc < 0.05 or wacc > 0.25:
        raise ValueError("discount rate outside model range")
    margins = [
        (
            y["Operating Income"] * (1 - y["Tax Rate For Calcs"])
            + y["Depreciation And Amortization"]
            - abs(y["Capital Expenditure"])
            + y["Change In Working Capital"]
        )
        / y["Total Revenue"]
        for y in rows[:3]
    ]
    cash = median(margins) * a["Total Revenue"]
    growth = max(-0.05, min(0.12, f["revenue"], info.get("revenueGrowth", 0.12)))
    if (
        info.get("industry") in ("Semiconductors", "Semiconductor Equipment & Materials")
        or info["sector"] == "Energy"
    ):
        growth = min(0.05, growth)
        cash = median(y["Total Revenue"] for y in rows[:3]) * median(margins)
    scenarios = [
        dcf(cash, growth + delta, wacc - shift, claims, shares)
        for delta, shift in [(-0.03, -0.01), (0, 0), (0.03, 0.01)]
    ]
    history = [
        v
        for k, v in record["pe"].items()
        if 2 <= v <= 100
        and k <= record["day"]
        and (date.fromisoformat(record["day"]) - date.fromisoformat(k)).days <= 5 * 366
        and record["annual"].get(k, {}).get("Diluted EPS", 0) > 0
    ]
    if len(history) < 3:
        raise ValueError("fewer than three usable annual P/E readings")
    if len(peers) < 2:
        raise ValueError("fewer than two profitable industry peers")
    normalized = min(info["trailingEps"], a["Normalized Income"] / shares)
    if normalized <= 0:
        raise ValueError("no sustainable positive EPS")
    hist = median(history) * normalized
    comp = median(peers.values()) * normalized
    low, base, high = [
        0.5 * x + factor * (0.3 * hist + 0.2 * comp)
        for x, factor in zip(scenarios, (0.85, 1, 1.15))
    ]
    if min(base, scenarios[1]) <= 0 or not all(isfinite(x) for x in (low, base, high)):
        raise ValueError("nonpositive or invalid cash-flow valuation")
    spread = (max(hist, comp, scenarios[1]) - min(hist, comp, scenarios[1])) / base
    if spread > 0.8:
        f["alerts"].append("Methods diverge by over 80% of fair value")
    mos = 100 * (base - p) / base
    val_pts, band = valuation_band(mos)
    return dict(
        low=low,
        base=base,
        high=high,
        mos=mos,
        upside=100 * (base / p - 1),
        band=band,
        width=(high - low) / base,
        val_pts=val_pts,
        dcf=scenarios[1],
        historical=hist,
        peer=comp,
        pe_n=len(history),
        peer_names=sorted(peers),
        wacc=wacc,
        growth=growth,
        rf=rf,
        spread=spread,
    )

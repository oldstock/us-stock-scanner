"""Telegram plain text and local previews share one formatter."""

from collections import Counter

from .market import PH, closing
from .policy import ACC, AVOID, BUY, EXCLUDED, LIMITS, NA, STRONG, WAIT, WATCH

ICON = {
    STRONG: "🟢",
    BUY: "🟢",
    ACC: "🔵",
    WATCH: "🟡",
    WAIT: "🟠",
    AVOID: "🔴",
    NA: "⚪",
    EXCLUDED: "⚪",
}
ACTIONS = {
    STRONG: "Prioritize entry research. Verify earnings, assumptions and concentration first.",
    BUY: "Review a staged entry only after checking the latest filing and portfolio fit.",
    ACC: "Monitor for trend recovery before considering an entry.",
    WATCH: "Monitor the unmet criteria before considering an entry.",
    WAIT: "Defer entry and reassess after the condition changes.",
    AVOID: "Avoid new exposure pending a fundamental review.",
    NA: "No entry signal. Resolve the data or model gap first.",
    EXCLUDED: "No entry signal under the current eligibility rules.",
}


def money(x):
    return f"${x:,.2f}"


def pct(x):
    return "n/a" if x is None else f"{x:+.1%}"


def market(q):
    lines = [f"US close · {q['day']} ET"]
    for s, name in [("^GSPC", "S&P 500"), ("^NDX", "Nasdaq-100")]:
        lines.append(name + " · " + q["markets"].get(s, {}).get("trend", "unavailable"))
    if q["breadth"] is not None:
        lines.append(f"{q['breadth']:.0%} above SMA200 ({q['breadth_n']} symbols)")
    return "\n".join(lines)


def card(r):
    was = r.get("was")
    change = (
        (" · NEW" if r["label"] in (STRONG, BUY) and was not in (STRONG, BUY) else " · was " + was)
        if was
        else ""
    )
    return (
        f"{ICON[r['label']]} {r['symbol']} · {r['score']:g}/100 · {r['trend']}{change}\n"
        f"{money(r['price'])} → est. {money(r['base'])} · MOS {r['mos']:.1f}% · gap {r['upside']:+.1f}%"
    )


def summary(q):
    n = q["counts"]
    rows = q["results"]
    ph = closing(q["day"]).astimezone(PH)
    lines = [
        "BLUECHIP · Closing report",
        market(q),
        f"Close in Manila · {ph:%d %b %H:%M} PHT",
        f"{len(rows)} symbols · {sum('score' in r for r in rows.values())} scored",
        f"Strong {n.get(STRONG, 0)} · Buy {n.get(BUY, 0)} · Monitor {n.get(ACC, 0) + n.get(WATCH, 0)}",
        f"Wait {n.get(WAIT, 0)} · Avoid {n.get(AVOID, 0)} · Outside {n.get(EXCLUDED, 0)}",
        f"Insufficient data/model {n.get(NA, 0)}",
    ]
    if q.get("failures"):
        lines.append(f"Price/feed gaps · {q['failures']} (rate-limited {q.get('rate_limited', 0)})")
    if n.get(NA):
        lines.append(
            "Top gaps · "
            + " / ".join(
                f"{k} ({v})"
                for k, v in Counter(
                    r["reason"] for r in rows.values() if r["label"] == NA
                ).most_common(2)
            )
        )
    if q["top"]:
        lines.append("\nEntry research")
        for s in q["top"]:
            lines.append(card(rows[s]) + "\n" + rows[s]["label"])
    elif any("score" in r for r in rows.values()):
        lines.append("\nNo entry candidates among scored stocks.")
    else:
        lines.append("\nDATA ALERT · No complete scores. Check sources and session.")
    if q["watch"]:
        lines.append("\nNear misses")
        for s in q["watch"]:
            r = rows[s]
            lines.append(f"{s} · {r['mos']:.1f}% MOS · {r['trend']}\n{r['reason']}")
    lines.append("\nMOS = discount to estimated value. Research only.")
    if q["top"]:
        lines.append(
            "Review " + ", ".join(q["top"][:2]) + " first. Check filings and news before entry."
        )
    elif q["watch"]:
        lines.append("Wait. Monitor " + ", ".join(q["watch"]) + ".")
    else:
        lines.append("Defer entry. Review coverage and risks.")
    lines.append("Details · /scan " + next(iter(q["top"] or q["watch"] or ["AMZN"])))
    return "\n".join(lines)


def detail(r, mode="scan"):
    sections = [
        f"BLUECHIP · {r['symbol']} · {r['day']} ET",
        r.get("name", r["symbol"]) + " · " + r.get("industry", ""),
        "Source · " + r.get("source", "unavailable") + " · regular session",
    ]
    if "price" in r:
        p = r["price"]
        sections.append(f"Close {money(p)} ({pct(p / r['prior'] - 1)}) · prior {money(r['prior'])}")
        if mode in ("scan", "value") and r.get("references"):
            v = r["references"]
            sections.extend(
                [
                    "Equity references only · no composite score",
                    f"Book/share {money(v['book'])} · ROE {v['roe']:.1%}",
                    f"Peer P/B value {money(v['peer_book'])} · residual income {money(v['residual'])}",
                    f"5y level book · cost of equity {v['ke']:.1%}",
                ]
            )
        if mode in ("scan", "value") and "base" in r:
            b = r["base"]
            confidence = (
                "Low"
                if r["width"] > 0.6 or r["spread"] > 0.8
                else "Moderate"
                if r["width"] > 0.3 or r["pe_n"] < 5
                else "Higher"
            )
            sections.extend(
                [
                    "\n" + r["band"] + f" · {confidence} confidence",
                    f"DCF {money(r['dcf'])} · P/E {money(r['historical'])} · peers {money(r['peer'])}",
                    f"WACC {r['wacc']:.1%} · growth {r['growth']:.1%} · terminal 2.5%",
                    f"P/E history {r['pe_n']}y · {len(r['peer_names'])} industry peers",
                    f"Conservative {money(r['low'])} ({pct(r['low'] / p - 1)})",
                    f"Base {money(b)} ({pct(b / p - 1)}) · MOS {r['mos']:.1f}%",
                    f"Optimistic {money(r['high'])} ({pct(r['high'] / p - 1)})",
                    "Scenarios are estimates, not price floors or targets.",
                    "Discount levels · "
                    + " · ".join(f"{x}% {money(b * (1 - x / 100))}" for x in (10, 20, 30, 40)),
                ]
            )
            if mode == "value":
                sections.append("Peers · " + ", ".join(r["peer_names"]))
        if mode == "scan" and "health" in r:
            coverage = f"{r['coverage']:.1f}×" if r["coverage"] is not None else "no interest"
            sections.extend(
                [
                    f"\nFY {r['year']} · latest quarter {r['quarter']}",
                    f"Debt/equity {r['de']:.2f} · current {r['current']:.2f} · cover {coverage}",
                    f"FCF positive {r['fcf_years']}/3y · net debt/EBITDA {r['leverage']:.1f}×",
                    f"3y CAGR · revenue {pct(r['revenue'])} · EPS {pct(r['eps'])}",
                    f"ROE {r['roe']:.1%} · ROIC {r['roic']:.1%} · margin Δ {r['margin'] * 100:+.1f} pp",
                ]
            )
        if mode in ("scan", "trend"):
            sections.extend(
                [
                    "\nTrend · " + r["trend"] + (" · " + r["cross"] if r["cross"] else ""),
                    f"SMA 20/50/200 · {r['ma20']:.2f} / {r['ma50']:.2f} / {r['ma200']:.2f}",
                    f"RSI {r['rsi']:.1f} · MACD {r['macd']} · volume {r['volume']:.2f}×",
                    f"52w low {money(r['low52'])} ({pct(p / r['low52'] - 1)}) · high {money(r['high52'])} ({pct(p / r['high52'] - 1)})",
                    f"63-session return {pct(r['ret63'])} · vs. indices (pp) "
                    + " / ".join(f"{k} {v * 100:+.1f}" for k, v in r["relative"].items()),
                ]
            )
        if mode in ("scan", "risk"):
            sections.append(
                f"\nATR (14) {r['atr']:.1%} · 20d turnover ${r['liquidity'] / 1e6:,.1f}M"
            )
            if "risk" in r:
                when = (
                    f"{r['earnings_day']} ({r['earnings']} sessions)"
                    if r["earnings_day"]
                    else "unknown"
                )
                sections.extend(
                    [
                        f"Beta {r['beta']:.2f} · scenario spread {r['width']:.0%}",
                        "Earnings " + ("est. " if r["estimate"] else "") + when,
                    ]
                )
            sections.append("Check filings and current news manually.")
    if "score" in r:
        sections.extend(
            [
                "\nValue / Health / Quality / Trend / Timing / Risk",
                " · ".join(f"{x:g}/{m}" for x, m in zip(r["parts"], LIMITS))
                + f" = {r['score']:g}/100",
            ]
        )
    for a in r["alerts"] + r["flags"]:
        if a not in r["reason"]:
            sections.append("⚠ " + a)
    if r.get("was"):
        sections.append("Previous · " + r["was"])
    sections.extend(
        ["\n" + ICON[r["label"]] + " " + r["label"].upper(), r["reason"], ACTIONS[r["label"]]]
    )
    return "\n".join(sections)

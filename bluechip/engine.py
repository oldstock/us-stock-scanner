"""Evaluate all securities, then rank at most one share class per issuer."""

from collections import Counter
from datetime import date, datetime, timezone
from math import isfinite
from statistics import median

from .feed import sector_gap
from .policy import (
    ACC,
    AVOID,
    BUY,
    EXCLUDED,
    LABELS,
    NA,
    STRONG,
    WAIT,
    WATCH,
    classify,
    fundamental,
    risk_metrics,
    valuation,
)
from .technical import averages, frame, technical


def fiscal_date(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).date().isoformat()


def elapsed(day, earlier):
    return (date.fromisoformat(day) - date.fromisoformat(earlier)).days


def peers_for(s, universe, records):
    rec = records[s]
    industry = rec["info"].get("industry")
    if not industry:
        return {}
    used = {universe[s]["issuer"]}
    peers = {}
    for ticker in sorted(universe):
        spec = universe[ticker]
        if spec["issuer"] in used or not (spec["sp"] or spec["nd"]):
            continue
        other = records.get(ticker, {})
        x = other.get("info", {})
        pe = x.get("trailingPE", 0)
        if (
            other.get("day") == rec["day"]
            and x.get("industry") == industry
            and not other.get("issue")
            and x.get("financialCurrency") == "USD"
            and 2 <= pe <= 100
            and x.get("trailingEps", 0) > 0
        ):
            peers[ticker] = pe
            used.add(spec["issuer"])
    return peers


def specialist(info, records, day, rf):
    """Separate equity references for banks and insurers. Never applied as an entry signal."""
    group = info["industry"]
    if not group.startswith(("Banks -", "Insurance -")):
        return {}
    book = info.get("bookValue", 0)
    roe = info.get("returnOnEquity", 0)
    beta = info.get("beta", 0)
    if not (book > 0 and 0 < roe < 0.5 and 0 < beta < 5 and rf and 0 < rf < 0.15):
        return {}
    peers = []
    for r in records.values():
        x = r.get("info", {})
        pb = x.get("priceToBook", 0)
        if (
            r.get("day") == day
            and x.get("industry") == group
            and x.get("symbol") != info.get("symbol")
            and x.get("financialCurrency") == "USD"
            and 0.1 <= pb <= 8
        ):
            peers.append(pb)
    ke = rf + 0.05 * beta
    if len(peers) < 2 or ke <= 0.035:
        return {}
    # Five years of constant book and ROE, then ROE fades to required return.
    excess = book * (roe - ke) * sum((1 + ke) ** -i for i in range(1, 6))
    return {
        "book": book,
        "roe": roe,
        "peer_book": median(peers) * book,
        "residual": book + excess,
        "ke": ke,
    }


def analyze(s, day, universe, records, markets, rf, manual=None):
    result = {
        "symbol": s,
        "day": day,
        "issuer": universe[s]["issuer"],
        "label": NA,
        "reason": "Missing session data",
        "alerts": [],
        "flags": [],
    }

    def finish(label, reason):
        result.update(label=label, reason=reason)
        return result

    r = records.get(s, {})
    if r.get("error") == "outside NYSE/Nasdaq common equities":
        return finish(EXCLUDED, r["error"])
    if r.get("error") or r.get("day") != day or r.get("symbol") != s:
        return finish(NA, r.get("error", "Session or ticker mismatch"))
    try:
        info = r["info"]
        result.update(
            name=info.get("longName") or info.get("shortName", s),
            sector=info.get("sector", "Unknown"),
            industry=info.get("industry", "Unknown"),
            source=r["source"],
            captured=r["captured"],
        )
        t = technical(frame(r))
        result.update(t)
        result["relative"] = {k: t["ret63"] - v["ret63"] for k, v in markets.items()}
        if not info.get("industry") or not info.get("sector"):
            return finish(NA, "No industry classification")
        if r.get("issue"):
            return finish(EXCLUDED if info.get("marketCap", 1e10) < 1e10 else NA, r["issue"])
        if info["marketCap"] < 1e10 or t["liquidity"] < 25e6:
            return finish(EXCLUDED, "Below $10B market cap or $25M daily liquidity")
        if manual:
            return finish(AVOID, "Manual review flag: " + manual)
        if not 0 <= elapsed(day, fiscal_date(info["mostRecentQuarter"])) <= 185:
            return finish(NA, "Stale quarterly data")
        if sector_gap(info):
            result["references"] = specialist(info, records, day, rf)
            return finish(NA, sector_gap(info))
        years = sorted(
            [d for d, y in r["annual"].items() if "Total Revenue" in y and d <= day], reverse=True
        )
        if len(years) < 4 or any(
            not 335 <= elapsed(i, j) <= 395 for i, j in zip(years[:3], years[1:4])
        ):
            return finish(NA, "Four consecutive years needed for three-year growth")
        result.update(year=years[0], quarter=fiscal_date(info["mostRecentQuarter"]))
        if (
            elapsed(day, years[0]) > 475
            or abs(elapsed(years[0], fiscal_date(info["lastFiscalYearEnd"]))) > 10
        ):
            return finish(NA, "Annual reports stale or inconsistent")
        rows = [r["annual"][d] for d in years[:4]]
        if min(y["Total Revenue"] for y in rows) <= 0:
            return finish(NA, "Invalid revenue")
        if info.get("trailingEps", 1) <= 0 or rows[0]["Operating Income"] <= 0:
            return finish(AVOID, "Unprofitable. Speculative review only")
        f = fundamental(rows, info)
        result.update(f)
        if rf is None:
            return finish(NA, "Missing same-session Treasury yield")
        v = valuation(r, rows, f, peers_for(s, universe, records), rf, t["price"])
        result.update(v)
        risk = risk_metrics(day, info, t["atr"], v["width"])
        result.update(risk)
        parts = [
            v["val_pts"],
            f["health"],
            f["quality"],
            t["trend_score"],
            t["timing"],
            risk["risk"],
        ]
        score = sum(parts)
        if not isfinite(score) or not 0 <= score <= 100:
            raise ValueError("Invalid score")
        result.update(parts=parts, score=score)
        return finish(
            *classify(
                score,
                v["mos"],
                f["health"],
                f["quality"],
                t["trend"],
                risk["earnings"],
                v["width"],
                risk["risk"],
                f["flags"],
                f["alerts"],
            )
        )
    except (TypeError, KeyError, ValueError, IndexError, ArithmeticError) as e:
        why = "Missing field " + str(e) if isinstance(e, KeyError) else str(e)
        if result["flags"]:
            return finish(AVOID, ", ".join(result["flags"]) + " • " + why)
        return finish(NA, why or type(e).__name__)


def rank(r):
    return (
        LABELS.index(r["label"]),
        -r.get("score", 0),
        r.get("width", 1),
        -r.get("mos", 0),
        r["symbol"],
    )


def shortlist(results):
    unique = {}
    for r in sorted(results.values(), key=rank):
        unique.setdefault(r["issuer"], r)
    top = [r["symbol"] for r in unique.values() if r["label"] in (STRONG, BUY)][:5]
    watch = [
        r["symbol"]
        for r in unique.values()
        if r["label"] in (ACC, WATCH, WAIT)
        and "score" in r
        and r["mos"] >= 0
        and r["health"] >= 14
        and r["quality"] >= 12
    ][:3]
    return top, watch


def evaluate(day, universe, records, previous=None, flags=None):
    markets = {}
    for ticker in ("^GSPC", "^NDX"):
        try:
            if records[ticker]["day"] == day:
                markets[ticker] = averages(frame(records[ticker]).Close)
        except (KeyError, ValueError, IndexError):
            continue
    try:
        rate = records["^TNX"]
        rf = (
            rate["bars"]["data"][-1][3] / 100
            if rate["day"] == day and rate["bars"]["index"][-1] == day
            else None
        )
    except (KeyError, IndexError, TypeError):
        rf = None
    results = {
        s: analyze(s, day, universe, records, markets, rf, (flags or {}).get(s)) for s in universe
    }
    prev = previous.get("results", {}) if previous and previous["day"] < day else {}
    for s, r in results.items():
        if s in prev and prev[s]["label"] != r["label"]:
            r["was"] = prev[s]["label"]
    top, watch = shortlist(results)
    technicals = [
        r
        for r in results.values()
        if "ma200" in r and (universe[r["symbol"]]["sp"] or universe[r["symbol"]]["nd"])
    ]
    breadth = (
        sum(r["price"] > r["ma200"] for r in technicals) / len(technicals) if technicals else None
    )
    return dict(
        day=day,
        results=results,
        markets=markets,
        breadth=breadth,
        breadth_n=len(technicals),
        top=top,
        watch=watch,
        counts=dict(Counter(r["label"] for r in results.values())),
    )

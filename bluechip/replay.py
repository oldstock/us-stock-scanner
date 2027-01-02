"""Forward outcomes for frozen signals, or separate month-end trend diagnostics."""

import argparse
from datetime import datetime
from pathlib import Path
from statistics import mean, median

import numpy as np
import pandas as pd

from .feed import read, write
from .market import CAL, closing
from .technical import technical

HORIZONS = (63, 126, 252, 504)
FUNDS = ("SPY", "QQQ")


def load(folder, symbol):
    data = pd.read_csv(folder / (symbol + ".csv"), index_col=0)
    if not data.index.is_unique or not data.index.is_monotonic_increasing:
        raise ValueError("Bad date order")
    return data


def forward(df, days, cost):
    # Adjust the next open using that day's own split/dividend factor.
    bars = df.reindex(days)
    init = bars.iloc[0]
    start = init["Open"] * init["Adj Close"] / init["Close"]
    prices = bars["Adj Close"].to_numpy(dtype=float)
    if start <= 0 or not np.isfinite(start) or not np.isfinite(prices).all() or np.min(prices) < 0:
        raise ValueError("Incomplete price path, check for delistings")
    wealth = np.r_[1.0, prices / start / (1 + cost)]
    wealth[-1] *= 1 - cost
    drawdown = wealth / np.maximum.accumulate(wealth) - 1
    return float(wealth[-1] - 1), float(drawdown.min())


def archive_events(folder):
    for filename in sorted(folder.glob("*/report.json")):
        q = read(filename)
        day = q["day"]
        collected = datetime.fromisoformat(q["captured"])
        if not closing(day) <= collected < CAL.session_open(CAL.next_session(day)).to_pydatetime():
            raise ValueError("Late snapshot, refusing look-ahead: " + day)
        membership = read(filename.parent / "members.json")
        if not membership:
            raise ValueError("Missing original membership")
        for s in q["top"]:
            if s in membership:
                yield day, s, q["results"][s]["label"]


def trend_events(prices, tickers):
    for s in tickers:
        df = prices[s]
        for i in range(251, len(df)):
            day = df.index[i]
            if CAL.next_session(day).month == int(day[5:7]):
                continue
            window = df.iloc[max(0, i - 319) : i + 1]
            if (
                window.index.tolist()
                != CAL.sessions_in_range(window.index[0], day).strftime("%Y-%m-%d").tolist()
            ):
                raise ValueError("Missing trading session")
            yield day, s, technical(window)["trend"]


def analyze(events, prices, bps=10):
    if not 0 <= bps < 10000:
        raise ValueError("Invalid transaction cost")
    records = []
    pending = 0
    missing = []
    end = min(prices[t].index[-1] for t in FUNDS)
    for day, s, signal in events:
        start = CAL.sessions.get_loc(day) + 1
        for n in HORIZONS:
            days = CAL.sessions[start : start + n].strftime("%Y-%m-%d")
            if len(days) < n or days[-1] > end:
                pending += 1
                continue
            try:
                ret, dd = forward(prices[s], days, bps / 10000)
                benchmarks = {k: forward(prices[k], days, bps / 10000)[0] for k in FUNDS}
                records.append(
                    dict(
                        day=day,
                        ticker=s,
                        signal=signal,
                        entry=days[0],
                        exit=days[-1],
                        sessions=n,
                        net=ret,
                        drawdown=dd,
                        **benchmarks,
                    )
                )
            except (ValueError, KeyError):
                missing.append([day, s, n])
    stats = {}
    for n in HORIZONS:
        group = [r for r in records if r["sessions"] == n]
        if not group:
            continue
        returns = [r["net"] for r in group]
        stats[str(n)] = {
            "observations": len(group),
            "mean": mean(returns),
            "median": median(returns),
            "win_fraction": mean([v > 0 for v in returns]),
            "worst_path_drawdown": min(r["drawdown"] for r in group),
            "mean_excess": {k: mean(r["net"] - r[k] for r in group) for k in FUNDS},
        }
    return {
        "missing": missing,
        "pending": pending,
        "events": records,
        "summary": stats if not missing else {},
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("prices", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--bps", type=float, default=10)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--archive", type=Path)
    g.add_argument("--technical", nargs="+")
    a = p.parse_args()
    prices = {s: load(a.prices, s) for s in FUNDS}
    if a.archive:
        events = list(archive_events(a.archive))
        for s in {r[1] for r in events}:
            if (a.prices / (s + ".csv")).exists():
                prices[s] = load(a.prices, s)
        mode = "archived shortlist events"
    else:
        for s in a.technical:
            prices[s] = load(a.prices, s)
        events = list(trend_events(prices, a.technical))
        mode = "price-only monthly trend diagnostics, not strategy returns"
    report = analyze(events, prices, a.bps)
    report.update(mode=mode, signal_count=len(events), cost_per_side_bps=a.bps)
    write(a.output, report)
    print(
        mode,
        len(events),
        "signals,",
        len(report["events"]),
        "mature outcomes,",
        len(report["missing"]),
        "missing",
    )
    if report["missing"]:
        raise SystemExit(
            "Incomplete outcomes. Supply verified delisting returns or missing prices."
        )


if __name__ == "__main__":
    main()

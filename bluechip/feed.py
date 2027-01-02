"""Read-only Yahoo Finance adapter. Each capture belongs to one completed US session."""

import json
import math
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from .market import ET, UTC, closing, dates, latest

SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,5}(?:-[A-Z])?")
BENCH = ("^GSPC", "^NDX", "^TNX")
FIELDS = """symbol longName shortName quoteType exchange industry sector marketCap beta
currency financialCurrency regularMarketPrice regularMarketTime lastFiscalYearEnd
mostRecentQuarter trailingPE trailingEps totalDebt totalCash ebitda sharesOutstanding
impliedSharesOutstanding earningsTimestampStart earningsTimestampEnd earningsTimestamp
isEarningsDateEstimate earningsGrowth revenueGrowth freeCashflow totalRevenue
priceToBook bookValue returnOnEquity""".split()

ROWS = [
    "Total Revenue",
    "Operating Income",
    "Diluted EPS",
    "Diluted Average Shares",
    "Interest Expense",
    "Tax Rate For Calcs",
    "Net Income",
    "Normalized Income",
    "Stockholders Equity",
    "Current Assets",
    "Current Liabilities",
    "Total Debt",
    "Invested Capital",
    "Cash And Cash Equivalents",
    "Free Cash Flow",
    "Depreciation And Amortization",
    "Operating Cash Flow",
    "Capital Expenditure",
    "Change In Working Capital",
    "EBITDA",
    "Preferred Stock",
    "Minority Interest",
]


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as f:
        json.dump(data, f, allow_nan=False, ensure_ascii=False)
    Path(f.name).replace(path)


def read(path, default=None):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else default


def members():
    def table(pages, field, lo, hi):
        for page in pages:
            try:
                r = requests.get(
                    "https://en.wikipedia.org/wiki/" + page,
                    timeout=18,
                    headers={
                        "User-Agent": "BlueChip/1.0 (https://github.com/oldstock/us-stock-scanner)"
                    },
                )
                r.raise_for_status()
                for df in pd.read_html(BytesIO(r.content), flavor="lxml"):
                    if field in df and lo <= len(df) <= hi:
                        out = {
                            str(row[field]).strip().replace(".", "-"): row
                            for row in df.to_dict("records")
                        }
                        if len(df) == len(out) and all(SYMBOL.fullmatch(s) for s in out):
                            return out
            except (requests.RequestException, ValueError):
                continue
        raise ValueError("Cannot verify membership table for " + pages[0])

    sp = table(["List_of_S%26P_500_companies"], "Symbol", 495, 510)
    nd = table(["List_of_NASDAQ-100_companies", "Nasdaq-100"], "Ticker", 98, 105)
    if len(sp.keys() & nd.keys()) < 40:
        raise ValueError("Unexpected universe")
    return {
        s: {
            "sp": s in sp,
            "nd": s in nd,
            "issuer": str(sp.get(s, {}).get("CIK", s)),
            "group": sp.get(s, {}).get("GICS Sub-Industry", ""),
        }
        for s in sorted(sp.keys() | nd.keys())
    }


def stamp(seconds):
    return datetime.fromtimestamp(seconds, ET).date().isoformat()


def bars(t, day):
    h = t.history(period="2y", prepost=False, auto_adjust=False, actions=True, timeout=12)
    if h.empty:
        raise ValueError("no price history")
    h.index = h.index.strftime("%Y-%m-%d")
    h = h.loc[:day]
    if h.empty or h.index[-1] != day or not h.index.is_unique:
        raise ValueError("missing or stale closing price")
    h = h.tail(320)
    if t.ticker not in BENCH:
        if h.index[-252:].tolist() != dates(day):
            raise ValueError("need 252 complete sessions")
        if h[["Close", "High", "Low", "Volume"]].tail(252).isna().any().any():
            raise ValueError("incomplete OHLCV")
        if h.Volume.iloc[-1] <= 0:
            raise ValueError("no regular volume")
    return json.loads(
        h[["Open", "High", "Low", "Close", "Volume", "Adj Close"]].to_json(orient="split")
    )


def annual(t):
    out = {}
    for df in [t.income_stmt, t.balance_sheet, t.cashflow]:
        if df.empty:
            raise ValueError("annual statements missing")
        for dt, col in df.items():
            row = out.setdefault(dt.date().isoformat(), {})
            row.update(
                {
                    k: float(col[k])
                    for k in ROWS
                    if k in col and pd.notna(col[k]) and math.isfinite(col[k])
                }
            )
    return dict(sorted(out.items(), reverse=True))


def sector_gap(info):
    industry = info.get("industry", "")
    if "REIT" in industry:
        return "REIT needs verified NAV and AFFO"
    if info.get("sector") == "Financial Services" and industry not in {
        "Financial Data & Stock Exchanges",
        "Insurance Brokers",
    }:
        return "Needs sector-specific capital and solvency checks"
    if info.get("industry", "").startswith("Utilities - Regulated"):
        return "Regulated utility valuation unavailable"
    return None


def capture(s, day, cache=None):
    t = yf.Ticker(s)
    out = {
        "day": day,
        "symbol": s,
        "captured": datetime.now(UTC).isoformat(),
        "source": "Yahoo Finance",
    }
    out["bars"] = bars(t, day)
    if s in BENCH:
        return out
    info = t.info
    out["info"] = {k: info[k] for k in FIELDS if info.get(k) is not None}
    if (
        info.get("symbol") != s
        or info.get("quoteType") != "EQUITY"
        or info.get("currency") != "USD"
    ):
        raise ValueError("unsupported or unidentified security")
    if info.get("exchange") not in {"NYQ", "NMS", "NGM", "NCM"}:
        raise ValueError("outside NYSE/Nasdaq common equities")
    if (
        stamp(info.get("regularMarketTime", 0)) != day
        or info["regularMarketTime"] < closing(day).timestamp() - 60
    ):
        raise ValueError("session close not confirmed by quote")
    if abs(info["regularMarketPrice"] - out["bars"]["data"][-1][3]) > 0.011:
        raise ValueError("quote and daily close disagree")
    if info.get("financialCurrency") != "USD":
        out["issue"] = "foreign reporting currency or ADR requires reconciliation"
        return out
    if info.get("marketCap", 0) < 10e9:
        out["issue"] = "below $10B or unknown market cap"
        return out
    if sector_gap(info):
        return out
    key = info.get("lastFiscalYearEnd")
    path = cache / (s + ".json") if cache else None
    saved = read(path) if path else None
    if (
        saved
        and key
        and key == saved["fy"]
        and 0 <= (datetime.fromisoformat(day) - datetime.fromisoformat(saved["day"])).days <= 14
    ):
        out.update(annual=saved["annual"], pe=saved["pe"], fundamentals_asof=saved["day"])
        return out
    try:
        out["annual"] = annual(t)
    except ValueError:
        out["issue"] = "Missing annual statements"
        return out
    pe = t.get_valuation_measures(freq="yearly", periods=5)
    out["pe"] = (
        {}
        if "Trailing P/E" not in pe.index
        else {
            pd.Timestamp(k).date().isoformat(): float(v)
            for k, v in pe.loc["Trailing P/E"].items()
            if k != "Current" and pd.notna(v) and math.isfinite(v)
        }
    )
    if path and key and out["pe"] and len(out["annual"]) >= 4:
        write(path, dict(day=day, fy=key, annual=out["annual"], pe=out["pe"]))
    return out


def collect(day, symbols, folder, workers=3, refresh=False):
    if day != latest():
        raise ValueError("Live captures require the most recent completed session")
    folder = Path(folder) / day
    stop = threading.Event()

    def one(s):
        path = folder / (s + ".json")
        cached = read(path)
        if not refresh and cached and not cached.get("error") and cached.get("day") == day:
            return cached
        error = "rate limited"
        for attempt in range(2):
            if stop.is_set():
                break
            try:
                rec = capture(s, day, None if refresh else folder.parent.parent / "fundamentals")
                write(path, rec)
                return rec
            except YFRateLimitError:
                stop.set()
                break
            except (
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
                OverflowError,
                RuntimeError,
                OSError,
                requests.RequestException,
            ) as exc:
                error = str(exc)[:85] if type(exc) is ValueError else type(exc).__name__
            except Exception as exc:
                # Provider-specific network exceptions must not cancel unrelated symbols.
                error = type(exc).__name__
            time.sleep(1 + attempt)
        return {"symbol": s, "day": day, "error": error}

    result = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = [pool.submit(one, s) for s in dict.fromkeys([*BENCH, *symbols])]
        for i, job in enumerate(as_completed(jobs), 1):
            rec = job.result()
            result[rec["symbol"]] = rec
            if i % 25 == 0 or i == len(jobs):
                print(
                    f"{i}/{len(jobs)} fetched, {sum('error' in x for x in result.values())} errors",
                    flush=True,
                )
    return result

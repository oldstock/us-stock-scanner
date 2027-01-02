"""Orchestration for captures, daily reports and private watchlists."""

from datetime import datetime
from pathlib import Path

from .engine import analyze, evaluate
from .feed import SYMBOL, collect, members, read, write
from .market import CAL, UTC, closing, latest
from .report import summary


def extra(s):
    return {"issuer": s, "sp": False, "nd": False, "group": ""}


def symbols(root):
    items = read(root / "watch.json", [])
    if not all(isinstance(s, str) and SYMBOL.fullmatch(s) for s in items):
        raise ValueError("Invalid symbols in watchlist")
    return items


def scan(root, day, refresh=False, offline=False):
    root = Path(root)
    path = root / "archive" / day
    universe = read(path / "members.json")
    if not universe or refresh:
        if offline:
            raise ValueError("Missing archived universe")
        universe = members()
        write(path / "members.json", universe)
    universe = dict(universe)
    for s in symbols(root):
        universe.setdefault(s, extra(s))
    if offline:
        records = {p.stem: read(p) for p in (root / "raw" / day).glob("*.json")}
        for s, error in read(path / "errors.json", {}).items():
            records.setdefault(s, {"error": error})
    else:
        records = collect(day, universe, root / "raw", refresh=refresh)
        write(path / "errors.json", {s: r["error"] for s, r in records.items() if "error" in r})
    prev_day = CAL.previous_session(day).date().isoformat()
    previous = read(root / "archive" / prev_day / "report.json") or read(root / "prior.json")
    if previous and previous["day"] != prev_day:
        previous = None
    q = evaluate(day, universe, records, previous, read(root / "flags.json", {}))
    q["captured"] = datetime.now(UTC).isoformat()
    q["close"] = closing(day).isoformat()
    q["failures"] = sum(1 for s in universe if s not in records or records[s].get("error"))
    q["rate_limited"] = sum(r.get("error") == "rate limited" for r in records.values())
    if not offline:
        write(path / "report.json", q)
        write(root / "recent.json", q)
    return q


def lookup(root, q, s):
    day = q["day"]
    if not SYMBOL.fullmatch(s) or day != latest():
        raise ValueError("Only the latest completed session can be queried")
    if s in q["results"] and "price" in q["results"][s]:
        return q["results"][s]
    records = collect(day, [s], root / "raw")
    universe = read(root / "archive" / day / "members.json", {})
    universe.setdefault(s, extra(s))
    for other in universe:
        if other != s:
            rec = read(root / "raw" / day / (other + ".json"))
            if rec:
                records[other] = rec
    rate = records["^TNX"]
    rf = rate["bars"]["data"][-1][3] / 100 if "bars" in rate and rate["day"] == day else None
    return analyze(
        s, day, universe, records, q["markets"], rf, read(root / "flags.json", {}).get(s)
    )


def publish(root, q, send):
    """Do not retry an ambiguous send automatically. A timeout can follow acceptance."""
    if q["day"] != latest():
        raise ValueError("Cannot send stale report")
    folder = root / "sent"
    folder.mkdir(parents=True, exist_ok=True)
    key = folder / q["day"]
    try:
        key.touch(exist_ok=False)
    except FileExistsError:
        return False
    send(summary(q))
    key.write_text("sent", encoding="ascii")
    return True

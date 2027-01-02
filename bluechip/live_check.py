"""Small live canary. No Telegram credentials, delivery or saved price artifacts."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .engine import evaluate
from .feed import collect, members
from .market import latest
from .report import detail


def main():
    day = latest()
    universe = members()
    print(f"Index union {len(universe)} securities on {day}")
    symbols = ["AMZN", "EBAY", "DASH", "MELI", "MSFT", "UHS"]
    subset = {s: universe[s] for s in symbols if s in universe}
    with TemporaryDirectory() as work:
        records = collect(day, subset, Path(work) / "capture" / "raw", workers=2)
        q = evaluate(day, subset, records)
        for s, r in q["results"].items():
            print(s, "valued" if "score" in r else r["reason"])
        if len(q["markets"]) != 2:
            raise SystemExit("Benchmark history unavailable")
        if "price" not in q["results"]["AMZN"] or "score" not in q["results"]["AMZN"]:
            raise SystemExit("AMZN did not produce a complete assessment")
        if len(detail(q["results"]["AMZN"])) > 3600:
            raise SystemExit("Oversized reply")


if __name__ == "__main__":
    main()

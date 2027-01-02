"""BlueChip entry points. No Telegram traffic unless explicitly requested."""

import argparse
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .app import publish, scan
from .bot import Telegram, command
from .feed import read, write
from .market import UTC, closing, due, latest
from .report import summary


def run_daily(root, send=None, scheduled=False, offline=False, refresh=False, day=None):
    now = datetime.now(UTC)
    if scheduled:
        day = due(now)
        if not day or (root / "sent" / day).exists():
            print("No pending session")
            return
    day = day or latest(now)
    q = scan(root, day, refresh, offline)
    if not offline and (
        q["rate_limited"] or (q["failures"] > len(q["results"]) * 0.1 and scheduled)
    ):
        print(
            "Incomplete price feed. Waiting three minutes before resuming missing symbols.",
            flush=True,
        )
        time.sleep(180)
        q = scan(root, day)
    if send:
        print(f"{day} · {len(q['results'])} symbols · {len(q['top'])} shortlisted")
    else:
        print(summary(q))
    if offline:
        return q
    if send:
        if scheduled:
            remaining = (closing(day) + timedelta(minutes=30) - datetime.now(UTC)).total_seconds()
            if remaining > 0:
                time.sleep(remaining)
        publish(root, q, send)
    # Only non-private status and public index ticker labels are needed on ephemeral runners.
    public = read(root / "archive" / day / "members.json", {})
    write(
        root / "prior.json",
        dict(
            day=day,
            results={s: {"label": r["label"]} for s, r in q["results"].items() if s in public},
        ),
    )


def service(root, bot):
    def daily():
        while True:
            try:
                run_daily(root, bot.send, scheduled=True)
            except Exception as exc:
                print("Scan failed:", type(exc).__name__, flush=True)
                time.sleep(300)
            time.sleep(60)

    threading.Thread(target=daily, daemon=True).start()
    bot.serve(root)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, default=Path(".state"))
    p.add_argument(
        "--send", action="store_true", help="Deliver latest report to the configured chat"
    )
    group = p.add_mutually_exclusive_group()
    group.add_argument("--scheduled", action="store_true")
    group.add_argument("--offline", metavar="YYYY-MM-DD")
    group.add_argument("--command", help="Local Telegram preview, e.g. '/scan AMZN'")
    group.add_argument("--bot", action="store_true", help="Private long polling only")
    group.add_argument(
        "--service", action="store_true", help="Daily scans and private long polling"
    )
    group.add_argument("--refresh", action="store_true")
    args = p.parse_args()
    root = args.root
    if args.send and (args.offline or args.command or args.bot or args.service):
        p.error("--send is only for a live daily report")
    if args.command:
        print(command(args.command, root, read(root / "recent.json")))
    elif args.bot:
        Telegram().serve(root)
    elif args.service:
        service(root, Telegram())
    else:
        run_daily(
            root,
            Telegram().send if args.send else None,
            args.scheduled,
            bool(args.offline),
            args.refresh,
            args.offline,
        )

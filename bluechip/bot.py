"""Single private Telegram long-poller. No webhook changes or automatic broadcasts."""

import os
import time
from pathlib import Path

import requests

from .app import lookup, symbols
from .engine import rank
from .feed import SYMBOL, read, write
from .market import latest
from .report import card, detail, market, summary

HELP = """BlueChip · latest completed session
/scan — closing report
/scan AMZN — full assessment
/value AMZN · /trend AMZN · /risk AMZN
/compare AMZN MSFT
/top5 · /undervalued · /overvalued · /recovery
/watch AMZN · /unwatch AMZN · /watchlist
/market · /help"""


def command(text, root, q, resolve=lookup):
    words = text.strip().split()
    if not words or not words[0].startswith("/"):
        return HELP
    op = words[0][1:].split("@")[0].lower()
    args = [s.upper().replace(".", "-") for s in words[1:]]
    if len(args) > 2 or any(not SYMBOL.fullmatch(s) for s in args):
        return "Use a US ticker, for example /scan AMZN"
    if op in ("help", "start"):
        return HELP
    if op in ("watch", "unwatch") and len(args) == 1:
        current = set(symbols(root))
        if op == "watch":
            if len(current) >= 50:
                return "Watchlist limit reached"
            current.add(args[0])
        else:
            current.discard(args[0])
        write(root / "watch.json", sorted(current))
        return "Watchlist · " + (", ".join(sorted(current)) or "empty")
    if not q or q["day"] != latest():
        return "Latest completed session " + latest() + " is pending. No stale signal issued."
    if op == "market" and not args:
        return market(q)
    if op == "scan" and not args:
        return summary(q)
    if op in ("scan", "value", "trend", "risk") and len(args) == 1:
        return detail(resolve(root, q, args[0]), op)
    if op == "compare" and len(args) == 2:
        rows = [resolve(root, q, s) for s in args]
        return (
            q["day"]
            + " ET\n"
            + "\n\n".join(
                (card(r) if "score" in r else r["symbol"]) + "\n" + r["label"] + " · " + r["reason"]
                for r in rows
            )
        )
    if op == "watchlist":
        return (
            q["day"]
            + " ET\n"
            + (
                "\n".join(
                    s + " · " + q["results"].get(s, {}).get("label", "Use /scan " + s)
                    for s in symbols(root)
                )
                or "Empty watchlist"
            )
        )
    if op in ("top5", "undervalued", "overvalued", "recovery") and not args:
        rows = [r for r in q["results"].values() if "score" in r]
        if op == "top5":
            rows = [q["results"][s] for s in q["top"]]
        elif op == "undervalued":
            rows = sorted([r for r in rows if r["mos"] >= 20], key=rank)
        elif op == "overvalued":
            rows = sorted([r for r in rows if r["mos"] < -5], key=lambda r: r["mos"])
        else:
            rows = sorted(
                [r for r in rows if r["trend"] == "Recovering" and r["mos"] >= 10], key=rank
            )
        unique = {}
        for r in rows:
            unique.setdefault(r["issuer"], r)
        return (
            q["day"]
            + " ET · "
            + op
            + "\n"
            + (
                "\n\n".join(card(r) + "\n" + r["label"] for r in list(unique.values())[:5])
                or "No matching scored stocks. /scan shows data coverage."
            )
        )
    return HELP


class Telegram:
    def __init__(self, token=None, chat=None):
        self.url = (
            "https://api.telegram.org/bot" + (token or os.environ["TELEGRAM_BOT_TOKEN"]) + "/"
        )
        self.chat = str(chat or os.environ["TELEGRAM_CHAT_ID"])

    def api(self, method, **payload):
        for _ in range(3):
            try:
                response = requests.post(self.url + method, json=payload, timeout=45)
                data = response.json()
            except (requests.RequestException, ValueError):
                raise RuntimeError("Telegram network or JSON error") from None
            if response.status_code == 429:
                time.sleep(min(90, data.get("parameters", {}).get("retry_after", 5)))
                continue
            if not data.get("ok") or not response.ok:
                raise RuntimeError("Telegram request failed: " + str(response.status_code))
            return data["result"]
        raise RuntimeError("Telegram throttled")

    def send(self, text):
        for i in range(0, len(text), 3600):
            self.api("sendMessage", chat_id=self.chat, text=text[i : i + 3600])

    def handle(self, update, root):
        msg = update.get("message", {})
        if (
            str(msg.get("chat", {}).get("id")) != self.chat
            or msg.get("chat", {}).get("type") != "private"
            or str(msg.get("from", {}).get("id")) != self.chat
            or not msg.get("text", "").startswith("/")
        ):
            return
        try:
            reply = command(msg["text"], root, read(root / "recent.json"))
        except (ValueError, KeyError, OSError, RuntimeError):
            reply = "Data unavailable. No recommendation issued."
        self.send(reply)

    def serve(self, root):
        root = Path(root)
        path = root / "offset.json"
        offset = read(path, 0)
        if self.api("getWebhookInfo").get("url"):
            raise RuntimeError("Existing webhook detected. Polling disabled.")
        while True:
            try:
                for update in self.api(
                    "getUpdates", offset=offset, timeout=30, allowed_updates=["message"]
                ):
                    self.handle(update, root)
                    offset = update["update_id"] + 1
                    write(path, offset)
            except RuntimeError as exc:
                print(str(exc), flush=True)
                time.sleep(15)

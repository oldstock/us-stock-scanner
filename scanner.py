import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import requests
import yfinance as yf

CONFIG = {
    "tickers": ["AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD", "AVGO", "NFLX"],
    "min_price": 5.0,
    "max_price": 1000.0,
    "vol_multiplier": 1.2,
}

ET = ZoneInfo("America/New_York")
PHT = ZoneInfo("Asia/Manila")

def send_telegram(text: str) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    base = "https://" + "api.telegram.org" + "/bot"
    url = f"{base}{token}/sendMessage"

    for i in range(0, len(text), 4000):
        chunk = text[i : i + 4000]
        for _ in range(3):
            resp = requests.post(url, json={"chat_id": chat_id, "text": chunk}, timeout=20)
            if resp.status_code == 429:
                wait = resp.json().get("parameters", {}).get("retry_after", 5)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            break

def run_scan() -> str:
    data = yf.download(
        CONFIG["tickers"],
        period="2mo",
        interval="1d",
        auto_adjust=True,
        group_by="ticker",
        progress=False,
        threads=True,
    )

    now_et = datetime.now(ET)
    now_pht = now_et.astimezone(PHT)
    hits = []

    for ticker in CONFIG["tickers"]:
        if ticker not in data.columns.get_level_values(0):
            continue
        df = data[ticker].dropna().copy()
        if len(df) < 22:
            continue

        last_bar_date = df.index[-1].date()
        if last_bar_date == now_et.date() and (now_et.hour, now_et.minute) < (16, 5):
            df = df.iloc[:-1]

        latest = df.iloc[-1]
        avg_vol_20 = df["Volume"].iloc[-21:-1].mean()
        close = float(latest["Close"])
        vol = float(latest["Volume"])
        ratio = vol / avg_vol_20 if avg_vol_20 > 0 else 0.0

        if CONFIG["min_price"] <= close <= CONFIG["max_price"] and ratio >= CONFIG["vol_multiplier"]:
            hits.append(f"- {ticker}: ${close:.2f} | Vol {ratio:.2f}x 20d avg")

    header = (
        f"US Stock Scan\n"
        f"ET: {now_et.strftime('%Y-%m-%d %H:%M %Z')}\n"
        f"PHT: {now_pht.strftime('%Y-%m-%d %H:%M %Z')}\n"
    )
    body = "\n".join(hits) if hits else "No tickers matched current filter rules."
    return f"{header}\n{body}"

if __name__ == "__main__":
    send_telegram(run_scan())

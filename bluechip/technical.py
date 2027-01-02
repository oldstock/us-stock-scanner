"""Daily indicators. All calculations end at the specified trading session."""

import numpy as np
import pandas as pd

from .market import dates


def frame(record):
    df = pd.DataFrame(**record["bars"])
    if df.index[-1] != record["day"] or df.index[-252:].tolist() != dates(record["day"]):
        raise ValueError("missing or stale sessions")
    if not df.index.is_monotonic_increasing or not df.index.is_unique:
        raise ValueError("invalid price history")
    if not np.isfinite(df["Close"]).all() or (df["Close"] <= 0).any():
        raise ValueError("invalid closing prices")
    return df


def trend(p, m20, m50, m200, old50, recovered):
    if p > m20 > m50 > m200 and m50 > old50:
        return "Strong bullish", 10
    if p > m50 > m200:
        return "Bullish", 8
    if p > m20 > m50 and recovered:
        return "Recovering", 7
    if p < m20 < m50 < m200 and m50 < old50:
        return "Strong bearish", 0
    if p < m50 < m200:
        return "Bearish", 2
    if p < m50 and m50 > m200:
        return "Pullback", 4
    return "Mixed", 5


def averages(c):
    m20, m50, m200 = [c.rolling(n).mean() for n in (20, 50, 200)]
    rebound = bool((c.iloc[-21:-1] <= m50.iloc[-21:-1]).any())
    label, score = trend(
        c.iloc[-1], m20.iloc[-1], m50.iloc[-1], m200.iloc[-1], m50.iloc[-11], rebound
    )
    cross = ""
    if m50.iloc[-2] <= m200.iloc[-2] and m50.iloc[-1] > m200.iloc[-1]:
        cross = "Golden cross"
    elif m50.iloc[-2] >= m200.iloc[-2] and m50.iloc[-1] < m200.iloc[-1]:
        cross = "Death cross"
    return dict(
        trend=label,
        trend_score=score,
        cross=cross,
        ma20=float(m20.iloc[-1]),
        ma50=float(m50.iloc[-1]),
        ma200=float(m200.iloc[-1]),
        ret63=float(c.iloc[-1] / c.iloc[-64] - 1),
    )


def wilder(values, n=14):
    v = np.asarray(values, dtype=float)
    avg = v[:n].mean()
    for x in v[n:]:
        avg += (x - avg) / n
    return float(avg)


def technical(df):
    c, h, low, v = (df[k] for k in ("Close", "High", "Low", "Volume"))
    if (
        not np.isfinite(df[["High", "Low", "Volume"]]).all().all()
        or (h < low).any()
        or (h + 0.011 < c).any()
        or (low - 0.011 > c).any()
        or (v < 0).any()
        or (low <= 0).any()
        or v.iloc[-1] <= 0
    ):
        raise ValueError("invalid OHLCV data")
    p, prior = map(float, c.iloc[[-1, -2]])
    avg = v.iloc[-21:-1].mean()
    if avg <= 0:
        raise ValueError("missing baseline volume")
    rv = float(v.iloc[-1] / avg)
    change = np.diff(c)
    up = wilder(np.maximum(change, 0))
    down = wilder(np.maximum(-change, 0))
    rsi = 100 * up / (up + down) if up + down else 50
    rsi_pts = next(
        pts
        for cutoff, pts in [(20, 1), (30, 2), (45, 3), (60, 4), (70, 3), (80, 1), (101, 0)]
        if rsi < cutoff
    )
    line = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    hist = line - line.ewm(span=9, adjust=False).mean()
    if hist.iloc[-1] > 0:
        macd, mp = ("Bullish cross", 3) if hist.iloc[-4:-1].min() <= 0 else ("Bullish", 2)
    elif hist.iloc[-1] > hist.iloc[-2]:
        macd, mp = "Improving", 1
    else:
        macd, mp = "Weak", 0
    vp = (
        3
        if p > prior and rv >= 1.5
        else 2
        if p > prior and rv >= 1.2
        else 0
        if p < prior and rv >= 1.5
        else 1
    )
    tr = np.maximum(h.iloc[1:].values, c.values[:-1]) - np.minimum(
        low.iloc[1:].values, c.values[:-1]
    )
    return dict(
        **averages(c),
        price=p,
        prior=prior,
        high52=float(h.tail(252).max()),
        low52=float(low.tail(252).min()),
        atr=wilder(tr) / p,
        rsi=rsi,
        macd=macd,
        volume=rv,
        timing=rsi_pts + mp + vp,
        liquidity=float((c * v).iloc[-21:-1].mean()),
    )

from datetime import datetime, timezone
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
import requests

from bluechip import app, bot, feed
from bluechip import policy as p
from bluechip.engine import evaluate, shortlist
from bluechip.market import ET, closing, dates, due, latest
from bluechip.replay import analyze, archive_events, forward
from bluechip.report import detail, summary
from bluechip.technical import frame, technical, trend

DAY = "2026-12-31"


def epoch(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()


@pytest.fixture
def sample():
    u = {s: {"issuer": s, "sp": True, "nd": True} for s in ["TEST", "B", "C"]}
    records = {}
    for s in [*u, *feed.BENCH]:
        price = 4 if s == "^TNX" else 100
        c = np.linspace(0.85 * price, price, 252)
        h = pd.DataFrame(
            {"Open": c, "High": c + 0.6, "Low": c - 0.6, "Close": c, "Volume": 1e6, "Adj Close": c},
            index=dates(DAY),
        )
        annual = {}
        for i in range(4):
            scale = 1e9 / 1.12**i
            annual[f"{2025 - i}-12-31"] = {
                "Total Revenue": 60 * scale,
                "Operating Income": 12 * scale,
                "Tax Rate For Calcs": 0.2,
                "Interest Expense": 0.3 * scale,
                "Diluted EPS": 8 / 1.12**i,
                "Current Assets": 18 * scale,
                "Current Liabilities": 9 * scale,
                "Total Debt": 6 * scale,
                "Net Income": 8 * scale,
                "Normalized Income": 8 * scale,
                "Stockholders Equity": 40 * scale,
                "Diluted Average Shares": 1e9,
                "Invested Capital": 46 * scale,
                "Free Cash Flow": 8 * scale,
                "Depreciation And Amortization": 2 * scale,
                "Capital Expenditure": -5 * scale,
                "Change In Working Capital": -1.1 * scale,
            }
        info = dict(
            industry="Widgets",
            sector="Technology",
            marketCap=100e9,
            beta=1.1,
            mostRecentQuarter=epoch("2026-09-30"),
            lastFiscalYearEnd=epoch("2025-12-31"),
            financialCurrency="USD",
            totalDebt=6e9,
            totalCash=8e9,
            ebitda=14e9,
            sharesOutstanding=1e9,
            trailingEps=8,
            trailingPE=20,
            earningsTimestampStart=epoch("2027-02-01"),
        )
        records[s] = dict(
            symbol=s,
            day=DAY,
            source="test",
            captured="2026-12-31T21:30:00+00:00",
            annual=annual,
            pe={k: 20 for k in annual},
            info=info,
            bars=h.to_dict(orient="split"),
        )
    return u, records


@pytest.mark.parametrize(
    "date,expected",
    [
        ("2026-12-31T12:00", "2026-12-30"),
        ("2027-01-01T17:30", DAY),
        ("2026-11-27T12:59", "2026-11-25"),
        ("2026-11-27T13:01", "2026-11-27"),
        ("2026-07-06T16:00", "2026-07-06"),
        ("2027-01-03T10:30", DAY),
    ],
)
def test_calendar(date, expected):
    assert latest(datetime.fromisoformat(date).replace(tzinfo=ET)) == expected


def test_scheduler():
    assert closing("2026-11-27").hour == 18
    assert closing("2026-07-06").hour == 20
    assert due(datetime(2026, 12, 31, 16, 14, tzinfo=ET)) is None
    assert due(datetime(2026, 12, 31, 19, 10, tzinfo=ET)) == DAY
    assert due(datetime(2027, 1, 1, 12, tzinfo=ET)) is None


@pytest.mark.parametrize(
    "mos,pts", [(40, 35), (30, 32), (20, 28), (10, 22), (5, 17), (-5, 12), (-20, 6), (-20.01, 0)]
)
def test_valuation_boundaries(mos, pts):
    assert p.valuation_band(mos)[0] == pts


@pytest.mark.parametrize(
    "parameters,label",
    [
        ({}, p.STRONG),
        ({"score": 75, "mos": 20}, p.BUY),
        ({"mos": 19.99}, p.WATCH),
        ({"trend": "Strong bearish"}, p.ACC),
        ({"trend": "Mixed"}, p.ACC),
        ({"trend": "Recovering"}, p.STRONG),
        ({"score": 54}, p.WAIT),
        ({"health": 13.5}, p.WATCH),
        ({"quality": 11.5}, p.WATCH),
        ({"health": 8}, p.AVOID),
        ({"flags": ["restatement"]}, p.AVOID),
        ({"alerts": ["Review"]}, p.WATCH),
        ({"earnings": 3}, p.WAIT),
        ({"earnings": None}, p.WAIT),
        ({"width": 0.61}, p.WATCH),
        ({"risk": 1}, p.WATCH),
        ({"mos": -25}, p.WAIT),
    ],
)
def test_policy(parameters, label):
    defaults = dict(
        score=85, mos=30, health=16, quality=16, trend="Bullish", earnings=10, width=0.5, risk=3
    )
    assert p.classify(**(defaults | parameters))[0] == label


def test_dcf():
    assert p.dcf(10, 0, 0.1, 20, 2, terminal=0) == pytest.approx(40)
    with pytest.raises(ValueError):
        p.dcf(10, 0.01, 0.025, 0, 2)


@pytest.mark.parametrize(
    "args,label",
    [
        ((120, 115, 110, 105, 100, False), "Strong bullish"),
        ((113, 115, 110, 105, 100, False), "Bullish"),
        ((110, 105, 100, 115, 100, True), "Recovering"),
        ((80, 85, 90, 100, 95, False), "Strong bearish"),
        ((85, 80, 90, 100, 90, False), "Bearish"),
        ((92, 96, 99, 98, 99, False), "Pullback"),
        ((90, 90, 90, 90, 90, False), "Mixed"),
    ],
)
def test_trend(args, label):
    assert trend(*args)[0] == label


def test_actual_scoring(sample):
    u, recs = sample
    q = evaluate(DAY, u, recs)
    r = q["results"]["TEST"]
    assert r["label"] in (p.BUY, p.STRONG), r
    assert r["score"] == sum(r["parts"]) <= 100
    assert r["health"] == 20 and r["quality"] == 18
    assert r["quarter"] == "2026-09-30"
    assert r["volume"] == 1 and r["low"] < r["base"] < r["high"]
    assert r["high52"] == pytest.approx(100.6)
    assert r["base"] == pytest.approx(0.5 * r["dcf"] + 0.3 * 160 + 0.2 * 160)
    assert r["mos"] == pytest.approx(100 * (1 - 100 / r["base"]))
    assert r["upside"] == pytest.approx(r["base"] - 100)
    assert set(r["peer_names"]) == {"B", "C"}
    assert "RESEARCH" in detail(r).upper() or "staged" in detail(r)
    assert len(summary(q)) < 3600 and len(detail(r)) < 3600


def test_volume_rsi(sample):
    df = frame(sample[1]["TEST"])
    df.loc[DAY, "Volume"] = 2e6
    assert technical(df)["volume"] == 2
    assert technical(df)["rsi"] == 100
    df.loc[:, "Close"] = 100.0
    df.loc[:, "High"] = 101.0
    df.loc[:, "Low"] = 99.0
    assert technical(df)["rsi"] == 50


@pytest.mark.parametrize(
    "field",
    ["beta", "totalDebt", "mostRecentQuarter", "trailingEps", "ebitda", "sharesOutstanding"],
)
def test_missing_metric(sample, field):
    u, recs = sample
    del recs["TEST"]["info"][field]
    assert evaluate(DAY, u, recs)["results"]["TEST"]["label"] == p.NA


def test_stale_and_no_candidates(sample):
    u, recs = sample
    for r in recs.values():
        r["bars"]["index"][-1] = "2026-12-30"
    q = evaluate(DAY, u, recs)
    assert not q["top"] and q["counts"] == {p.NA: 3}
    assert "DATA ALERT" in summary(q)


def test_peers_missing(sample):
    u, recs = sample
    u["B"]["issuer"] = "C"
    r = evaluate(DAY, u, recs)["results"]["TEST"]
    assert r["label"] == p.NA and "peers" in r["reason"]


def test_earnings_and_flags(sample):
    u, recs = sample
    recs["TEST"]["info"]["earningsTimestampStart"] = epoch("2027-01-06")
    a = evaluate(DAY, u, recs)
    assert a["results"]["TEST"]["label"] == p.WAIT
    assert "TEST" in a["watch"]
    assert evaluate(DAY, u, recs, flags={"TEST": "audit"})["results"]["TEST"]["label"] == p.AVOID


def test_ranking():
    rows = {
        str(i): dict(
            symbol=str(i),
            issuer=i // 2,
            score=99 - i,
            mos=40,
            label=p.BUY if i < 14 else p.WATCH,
            health=20,
            quality=18,
        )
        for i in range(24)
    }
    assert shortlist(rows) == (["0", "2", "4", "6", "8"], ["14", "16", "18"])


def test_status_change(sample):
    u, recs = sample
    r = evaluate(DAY, u, recs, {"day": "2026-12-30", "results": {"TEST": {"label": p.WAIT}}})
    assert "NEW" in summary(r)
    r = evaluate(DAY, u, recs, {"day": DAY, "results": {"TEST": {"label": p.WAIT}}})
    assert "NEW" not in summary(r)


def test_one_delivery(sample, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "latest", lambda: DAY)
    messages = []
    q = evaluate(DAY, *sample)
    assert app.publish(tmp_path, q, messages.append)
    assert not app.publish(tmp_path, q, messages.append)
    assert messages == [summary(q)]
    with pytest.raises(ValueError):
        app.publish(tmp_path, q | {"day": "2025-01-02"}, messages.append)


def test_commands(sample, tmp_path, monkeypatch):
    q = evaluate(DAY, *sample)
    monkeypatch.setattr(bot, "latest", lambda: DAY)

    def local(root, q, s):
        return q["results"][s]

    def cmd(s):
        return bot.command(s, tmp_path, q, local)

    assert "TEST" in cmd("/watch test")
    assert "TEST" in cmd("/watchlist")
    assert "empty" in cmd("/unwatch TEST")
    assert "US ticker" in cmd("/scan ../../AMZN")
    assert "SMA" in cmd("/trend TEST")
    assert "Beta" in cmd("/risk TEST")
    assert "DCF" in cmd("/value TEST")
    for c in (
        "/scan",
        "/scan TEST",
        "/compare TEST B",
        "/top5",
        "/market",
        "/undervalued",
        "/overvalued",
        "/recovery",
    ):
        assert DAY in cmd(c)
    monkeypatch.setattr(bot, "latest", lambda: "2027-01-04")
    assert "pending" in cmd("/scan TEST")


def test_private_bot(tmp_path, monkeypatch):
    tg = bot.Telegram("dummy", "123")
    send = Mock()
    monkeypatch.setattr(tg, "send", send)
    for chat, sender, kind in [
        (123, 456, "private"),
        (123, 123, "group"),
        (456, 456, "private"),
        (123, 123, "private"),
    ]:
        tg.handle(
            {
                "message": {
                    "chat": {"id": chat, "type": kind},
                    "from": {"id": sender},
                    "text": "/help",
                }
            },
            tmp_path,
        )
    send.assert_called_once_with(bot.HELP)


def test_telegram_retry_and_no_token_leak(monkeypatch):
    tg = bot.Telegram("dummy", "123")
    err = Mock(status_code=429)
    err.json.return_value = {"parameters": {"retry_after": 0}}
    ok = Mock(status_code=200, ok=True)
    ok.json.return_value = {"ok": True, "result": {}}
    post = Mock(side_effect=[err, ok, requests.ConnectionError(tg.url)])
    monkeypatch.setattr(requests, "post", post)
    tg.send("test")
    with pytest.raises(RuntimeError) as failure:
        tg.send("more")
    assert "dummy" not in str(failure.value) and post.call_count == 3


def test_forward_price_and_costs():
    bars = pd.DataFrame(
        {"Open": [50, 110], "Close": [60, 120], "Adj Close": [30, 120]}, index=["a", "b"]
    )
    ret, _ = forward(bars, ["a", "b"], 0.001)
    assert ret == pytest.approx(120 / 25 * 0.999 / 1.001 - 1)


def test_replay_refuses_late_and_handles_missing(tmp_path):
    feed.write(
        tmp_path / DAY / "report.json",
        {"day": DAY, "captured": "2027-01-05T11:00:00+00:00", "top": []},
    )
    with pytest.raises(ValueError, match="Late snapshot"):
        list(archive_events(tmp_path))
    df = pd.DataFrame({"Open": 100.0, "Close": 101.0, "Adj Close": 101.0}, index=dates(DAY))
    report = analyze([(df.index[0], "X", "signal")], {"SPY": df, "QQQ": df})
    assert len(report["missing"]) == 2 and not report["summary"]
    report = analyze([(df.index[0], "X", "signal")], {"SPY": df, "QQQ": df, "X": df})
    assert report["events"][0]["entry"] == df.index[1]
    assert report["summary"]["63"]["mean_excess"]["QQQ"] == 0


def test_preview_escapes_markup_and_preserves_report(sample):
    from bluechip.preview import render

    q = evaluate(DAY, *sample)
    q["results"]["TEST"]["name"] = "</script><script>alert(1)</script>"
    page = render(q)
    assert page.count("</script>") == 1
    assert "__SNAPSHOT__" not in page
    assert "TEST" in page and "Closing report" in page


def test_bad_range_is_quarantined(sample):
    u, recs = sample
    recs["TEST"]["bars"]["data"][-1][1] = 1
    q = evaluate(DAY, u, recs)
    assert q["results"]["TEST"]["label"] == p.NA
    assert "TEST" not in q["top"]


def test_sector_model_and_valuation_never_mix(sample):
    u, recs = sample
    recs["TEST"]["info"]["industry"] = "REIT - Hotel"
    q = evaluate(DAY, u, recs)
    assert q["results"]["TEST"]["label"] == p.NA
    assert "NAV" in detail(q["results"]["TEST"])

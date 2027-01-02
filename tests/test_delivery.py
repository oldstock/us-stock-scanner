from datetime import datetime, timezone
from unittest.mock import Mock

import pandas as pd
import pytest

from bluechip import app, bot, feed
from bluechip.engine import specialist
from bluechip.market import closing, dates
from bluechip.policy import risk_metrics

DAY = "2026-12-31"


def test_bank_references_do_not_require_industrial_debt_ratios():
    info = dict(
        industry="Banks - Regional",
        bookValue=20,
        returnOnEquity=0.14,
        beta=1,
        financialCurrency="USD",
        sector="Financial Services",
        symbol="ABC",
    )
    records = {
        s: dict(day=DAY, info=info | dict(symbol=s, priceToBook=n))
        for s, n in [("ABC", 4), ("X", 1), ("Y", 2)]
    }
    refs = specialist(info, records, DAY, 0.04)
    assert refs["peer_book"] == 30 and 20 < refs["residual"] < 30
    assert feed.sector_gap(info) and not specialist(info, records, DAY, None)
    assert "NAV" in feed.sector_gap(info | dict(industry="REIT - Office"))
    assert not feed.sector_gap(info | dict(industry="Insurance Brokers"))


def test_calendar_uses_first_possible_earnings_session():
    cfg = dict(
        beta=1.2,
        earningsTimestampStart=epoch("2027-01-05"),
        earningsTimestampEnd=epoch("2027-01-09"),
    )
    assert risk_metrics(DAY, cfg, 0.03, 0.4)["earnings"] == 2


def epoch(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()


def test_capture_price_reconciliation(monkeypatch):
    t = Mock(ticker="ABC")
    monkeypatch.setattr(feed.yf, "Ticker", lambda s: t)
    t.history.return_value = pd.DataFrame(
        dict(Open=20, Close=20, High=21, Low=19, Volume=2e6, **{"Adj Close": 17}),
        index=pd.to_datetime(dates(DAY)),
    )
    t.info = dict(
        symbol="ABC",
        quoteType="EQUITY",
        exchange="NYQ",
        currency="USD",
        marketCap=35e9,
        financialCurrency="USD",
        regularMarketPrice=20,
        regularMarketTime=closing(DAY).timestamp(),
        sector="Financial Services",
        industry="Banks - Regional",
    )
    assert feed.capture("ABC", DAY)["bars"]["data"][-1][3] == 20
    t.history.assert_called_once_with(
        period="2y", prepost=False, auto_adjust=False, actions=True, timeout=12
    )
    t.history.return_value.index = pd.to_datetime(dates(DAY))
    t.info["regularMarketPrice"] = 21
    with pytest.raises(ValueError, match="disagree"):
        feed.capture("ABC", DAY)
    t.history.return_value.index = pd.to_datetime(dates(DAY))
    t.info["regularMarketTime"] -= 3600
    with pytest.raises(ValueError, match="not confirmed"):
        feed.capture("ABC", DAY)


def test_limit_stops_requests_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setattr(feed, "latest", lambda: DAY)
    mock = Mock(side_effect=feed.YFRateLimitError())
    monkeypatch.setattr(feed, "capture", mock)
    data = feed.collect(DAY, ["AMZN"], tmp_path / "raw", workers=1)
    assert mock.call_count == 1 and all(r["error"] == "rate limited" for r in data.values())
    mock.side_effect = lambda s, d, cache: {"symbol": s, "day": d}
    feed.collect(DAY, ["AMZN"], tmp_path / "raw", workers=1)
    feed.collect(DAY, ["AMZN"], tmp_path / "raw", workers=1)
    assert mock.call_count == 5


def test_network_errors_never_trigger_empty_market_label(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "members", lambda: {"ZZ": {"issuer": "ZZ", "sp": True, "nd": False}})
    monkeypatch.setattr(app, "collect", lambda *args, **kwargs: {"ZZ": {"error": "rate limited"}})
    q = app.scan(tmp_path, DAY)
    assert q["rate_limited"] == q["failures"] == 1
    assert "DATA ALERT" in app.summary(q)
    assert app.scan(tmp_path, DAY, offline=True)["counts"] == q["counts"]


def test_no_duplicate_after_ambiguous_send(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "latest", lambda: DAY)
    monkeypatch.setattr(app, "summary", lambda q: "preview")
    send = Mock(side_effect=RuntimeError("timeout"))
    with pytest.raises(RuntimeError):
        app.publish(tmp_path, {"day": DAY}, send)
    assert not app.publish(tmp_path, {"day": DAY}, send)
    assert send.call_count == 1


def test_bot_webhook_conflict(tmp_path, monkeypatch):
    tg = bot.Telegram("test", "123")
    monkeypatch.setattr(tg, "api", lambda method: {"url": "existing"})
    with pytest.raises(RuntimeError, match="webhook"):
        tg.serve(tmp_path)


def test_new_year_financials_reload(tmp_path, monkeypatch):
    t = Mock(ticker="AAA")
    monkeypatch.setattr(feed.yf, "Ticker", lambda s: t)
    monkeypatch.setattr(feed, "bars", lambda t, d: {"data": [[0, 0, 0, 50]]})
    t.info = dict(
        symbol="AAA",
        quoteType="EQUITY",
        exchange="NYQ",
        currency="USD",
        marketCap=35e9,
        regularMarketPrice=50,
        regularMarketTime=closing(DAY).timestamp(),
        financialCurrency="USD",
        sector="Technology",
        industry="Software",
        lastFiscalYearEnd=1,
    )
    old = {"fy": 1, "day": "2026-12-23", "annual": {"2025": {}}, "pe": {"2025": 12}}
    feed.write(tmp_path / "AAA.json", old)
    assert feed.capture("AAA", DAY, tmp_path)["fundamentals_asof"] == "2026-12-23"
    t.info["lastFiscalYearEnd"] = 2
    t.get_valuation_measures.return_value = pd.DataFrame()
    monkeypatch.setattr(feed, "annual", lambda t: {"2026": {}})
    assert "2026" in feed.capture("AAA", DAY, tmp_path)["annual"]

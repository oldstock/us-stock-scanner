# BlueChip

BlueChip screens the union of the S&P 500 and Nasdaq-100 at the US close. It shows up to five companies for entry research, three near misses, and the reasons other symbols could not be scored. It does not connect to a broker or place orders. A high score is a research prompt. Valuation assumptions, news, company disclosures, risk and portfolio fit still require review.

## Run a private preview

Use Python 3.13 and a virtual environment. On Windows activate with `.venv\Scripts\Activate.ps1`. On Linux use `source .venv/bin/activate`.

```sh
python -m venv .venv
# Activate the environment here.
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m ruff check .
python -m bluechip.live_check
python scanner.py
python scanner.py --command "/scan AMZN"
python -m bluechip.preview reports/closing.html
```

The first scan needs network access and may take several minutes. The HTML file works offline. It contains all saved results, including any private watchlist, so keep it private. The live sample uses a small peer set to verify provider connectivity. Only the full scan should be used for comparing companies.

Default runs print to the console. Use `--root PATH` to choose another state directory. A repeated same-session scan reuses captured data and resumes missing records. `--refresh` forces a full refetch. `--offline 2026-12-31` recomputes a local capture using current rules and manual flags, without delivering or replacing the original report. It needs the corresponding local raw data and membership file.

## Delivery options

Choose one daily sender. Two separate machines with independent state can send duplicate reports.

- **Daily reports on GitHub Actions.** The scheduled workflow runs only on the default branch. It uses repository secrets `BLUECHIP_BOT_TOKEN` and `BLUECHIP_CHAT_ID`. A manual dispatch previews by default. Only `main` can deliver. The check at 1:16, 4:16 and 7:16 p.m. New York time covers early closes and late runners. The XNYS calendar determines whether a session is due. The report targets close plus 30 minutes. Runner queues, slow providers and retries can delay it. The workflow caches the prior public ticker labels and send receipts. Cache eviction can lose them. GitHub runners do not persist full research archives or listen for incoming messages.
- **Daily reports and interactive commands together.** Run `python scanner.py --service` on one persistent host with a writable private state volume. Provide `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` through the host's secret manager. Run the preview scan once to initialize local data. Disable any other daily sender before enabling this mode. It checks the calendar every minute and listens only to the configured private chat. No public endpoint is necessary. The service needs a process supervisor and outbound HTTPS.
- **Command listener only.** `python scanner.py --bot` expects a current report in the same state directory as a separately scheduled scan. It refuses polling when a webhook exists. The read-only Telegram check validates bot identity, chat type and webhook status without reading conversation history or sending messages.
- **One explicit delivery.** `python scanner.py --send` delivers the latest session. `--scheduled --send` additionally applies the time gate. The sender reserves a session before posting. An empty receipt means the outcome may be ambiguous. Check the chat and job logs before manually clearing that receipt. No automatic retry occurs after an ambiguous send.

Never commit a token, chat ID, provider response, personal watchlist or generated preview. The project ignores `.state/`, `.env*` and `reports/`.

## Telegram commands

| Command | Result |
|---|---|
| `/scan`, `/market`, `/top5` | Current report, index trends and top candidates |
| `/scan AMZN` | Close, valuation, financial quality, trend, risks and decision |
| `/value AMZN`, `/trend AMZN`, `/risk AMZN` | Focused reviews |
| `/compare AMZN MSFT` | Side-by-side decision summaries |
| `/undervalued`, `/overvalued`, `/recovery` | Ranked subsets with assessment labels |
| `/watch AMZN`, `/unwatch AMZN`, `/watchlist` | Private watchlist for subsequent full scans |
| `/help` | Command reference |

The listener rejects stale reports. Symbols outside the index union are evaluated on demand against the saved industry peers. A previous close may be unavailable during an open session if no prior report was saved. Missing data never produces a positive entry signal.

## Model and safeguards

Membership comes from public [S&P 500](https://en.wikipedia.org/wiki/List_of_S%26P_500_companies) and [Nasdaq-100](https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies) tables with schema, size and overlap checks. They can lag official changes. The price feed uses Yahoo Finance via yfinance for personal research. Regular-session daily Close must agree with the same provider's regular market quote to about one cent and match the session date. This is a consistency check, not independent exchange certification. Split-adjusted history is used for technicals. Dividends are excluded from closing-price comparisons. Review provider terms before deploying or distributing data.

Eligibility requires a USD equity on NYSE or Nasdaq, USD financials, $10B market cap, $25M average dollar volume on the prior 20 sessions, 252 complete sessions and four fiscal endpoints for three-year growth. CIK deduplication prevents multiple S&P share classes taking multiple shortlist slots. Data failures and eligibility exclusions have separate labels.

| Points | Inputs |
|---|---|
| 35 | Discount to blended intrinsic value |
| 20 | Debt/equity, liquidity, interest coverage, positive free cash flow and net leverage |
| 20 | Revenue and EPS growth, ROE, ROIC and operating margin change |
| 10 | Ordered 20, 50 and 200-session trends, recovery and slope |
| 10 | Wilder RSI(14), MACD(12,26,9) and volume relative to the prior 20 sessions |
| 5 | Beta, ATR(14) as a fraction of price, next earnings date and scenario width |

The exact thresholds live in [policy.py](bluechip/policy.py) and [technical.py](bluechip/technical.py). A buy candidate needs 75 points, a 20% discount, health of 14/20, quality of 12/20 and a bullish or recovering trend. Strong candidates need 85 points and a 30% discount. Low volume alone cannot disqualify a company. Earnings within three sessions or an unknown date block entry. Material red flags, poor fundamentals, wide scenarios, disagreement between methods and weak trends override the score.

For profitable operating companies the base estimate blends 50% DCF, 30% historical P/E and 20% peer P/E. These are model assumptions, not validated forecasts.

- Five-year DCF starts with the median three-year FCFF margin times recent revenue. FCFF uses after-tax operating income plus depreciation, less capital expenditure, plus the signed working capital cash impact. Revenue growth uses the lower of historical CAGR and available recent growth, bounded from −5% to 12%. Energy and semiconductors use median revenue and a 5% growth cap.
- The discount rate uses the same-day US 10-year yield, reported beta, an assumed 5 percentage point equity premium, market capitalization and reported debt. Debt cost uses interest over debt bounded between the Treasury rate and that rate plus eight points. Terminal growth is 2.5%. The model adjusts for debt, cash and reported minority or preferred claims. It uses the largest of reported outstanding, implied and annual diluted shares.
- Historical P/E uses up to five available fiscal readings with at least three positive earnings observations. Peers need two distinct profitable issuers in the same reported industry. Multiples outside 2–100 are excluded. Normalized EPS uses the lower of trailing EPS and normalized annual income per share.
- Scenarios move annual growth by three points, discount rate inversely by one point and multiple-based values by 15%. A scenario width above 60% or method dispersion above 80% of base value blocks entry. The conservative case is not a loss limit.
- Banks and insurers may show book-value and residual-income references. Reliable solvency, regulated utility and REIT NAV/AFFO inputs are unavailable in this feed. Those cases have no composite score or entry signal. News, restatements and event risk need manual review. Put confirmed concerns in private `.state/flags.json`, for example `{"XYZ":"Review restatement"}`, and rerun the scan.
- Annual statements can be reused on a persistent host for at most 14 days when fiscal year end is unchanged. Force refresh after a restatement. Session data, report snapshots, manual flags and watchlists should remain private. A rate limit stops new requests, followed by one delayed resume.

## What the historical checks establish

`python -m bluechip.replay PRICE_DIR reports/outcomes.json --archive .state/archive` reads saved shortlist events with their original membership and rejects captures outside the interval from signal close to next open. Each ticker, SPY and QQQ needs a CSV beginning with ISO trading date and containing Open, High, Low, Close, Adj Close and Volume. Use consistently adjusted series and verified terminal payouts for delisted names. Missing outcomes suppress summary statistics. Entry is at the next adjusted open. Exits are after 63, 126, 252 and 504 sessions with a default 10 basis points per side. Overlapping events are not independent portfolio returns.

`python -m bluechip.replay PRICE_DIR reports/trends.json --technical AMZN MSFT AAPL` checks monthly trend classifications and subsequent prices separately. It cannot establish the historical performance of the value strategy. A multi-cycle study requires point-in-time financials, original membership, delisting coverage and contemporaneous earnings calendars. No present-day valuation is projected backward.

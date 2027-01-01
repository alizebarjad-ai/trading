# FX and Gold Fundamental / News Intelligence

## Scope

This increment extends the existing news and macro pipeline to EUR/USD, GBP/USD,
USD/JPY and XAU/USD. It does not create an autonomous trade signal. News tone and
macro drivers are evidence/context for the chief analyst; they must not bypass
the strategy, risk-kernel or execution controls.

## Connected public sources

- **FRED public CSV** (no key): Federal Funds Rate, ECB Deposit Facility Rate,
  US CPI, unemployment, Treasury yields and yield curve.
- **FRED public CSV additions**: 10-year real yield (DFII10), broad trade-weighted
  USD index (DTWEXBGS), VIXCLS, and OECD/FRED short-term interest-rate proxies for
  the UK and Japan (IRSTCI01GBM156N / IRSTCI01JPM156N).
- **ALFRED vintages**: enabled automatically by the FRED CLI when
  `FRED_API_KEY` is present. Without the key, FRED sync applies conservative
  series-specific fallback lags (45-60 days for monthly observations and 2 days
  for daily series) rather than pretending the observation date is the release
  date. The fallback is intentionally stale; ALFRED is preferred for research.
- **Official central-bank RSS**: Federal Reserve monetary-policy press
  releases, ECB press releases and Bank of England news are ingested directly
  from their official domains with higher source trust than aggregator results.
  Bank of Japan communications are ingested from its official English-language
  "What's New" and Statistics RSS feeds. Google News remains a supplementary
  discovery channel, not the primary source for BOJ announcements.
- **Google News RSS**: asset-aware searches for each FX pair and gold, including
  central-bank decisions, CPI, employment, USD drivers, bullion and gold demand.
  Original article URLs are retained. Google News is an aggregator, not a
  primary-source guarantee.
- **CFTC Commitments of Traders (COT)**: official public Socrata dataset
  kh3c-gbw2 (Disaggregated Combined), COMEX gold contract code 088691. This includes futures and options; managed-money long/short/spread,
  net positioning, open interest and weekly changes are ingested without an API
  key. CFTC reports are as of Tuesday and normally published Friday; the stored
  publication timestamp is conservatively estimated as Saturday 00:00 UTC.
  The actual local ingestion timestamp is retained separately, so historical
  backfills fetched today cannot leak into historical backtests.
- **Economic release result ingestion**: `aat_data.ingest.ingest_economic_release_results` persists append-only, idempotent Actual/Consensus revisions in `market_data.releases`, preserves the raw provider response, and separates source `published_at` from local `received_at`. It requires an explicit source, event key, reference period and unit; the source publication time must not be later than the raw response capture time or local receipt time. It does not fetch provider data.
- **Economic release result contract**: `macro_release_result` snapshots carry an immutable event key, reference period, actual, consensus, previous, revised previous, explicit unit, publication/receipt timestamps and source lineage. The Macro Agent selects the latest revision visible at `as_of` and exposes raw `actual - consensus` surprise with an above/below/in-line label. This is a storage/analysis contract only; no actual/consensus provider adapter is claimed connected by this change.
- **Official economic calendars**: the Federal Reserve FOMC calendar, BLS annual
  release schedule (CPI, Employment Situation/NFP, PPI, JOLTS and related releases),
  BEA schedule (GDP estimates and Personal Income and Outlays/PCE), Eurostat euro-indicator calendar (HICP flash/final inflation, GDP, unemployment, producer prices, industrial production and retail trade), and BOJ meeting,
  Outlook Report, Summary of Opinions and minutes schedules are ingested. ONS
  upcoming and cancelled release lists include UK CPI/PPI, GDP, labour market,
  retail sales and other high-value macro releases. Source
  timezone and event metadata are retained; known release times are normalized to UTC.
- **SEC EDGAR / SEC press RSS**: retained for equity fundamentals and company
  events; it is not treated as a fundamental source for spot gold or FX.

## Analysis behavior

- News instrument attribution recognizes XAU/USD and USD macro releases that
  materially affect the supported FX pairs and gold.
- News event classes prioritize gold demand and geopolitical risk over generic
  event categories.
- The Macro Agent emits a separate `asset_context`:
  - FX: base-vs-quote short-term interest-rate differential, with explicit
    labeling that it is context, not a forecast.
  - Gold: 20-day changes in US real yields, broad USD and VIX. The gold score is
    withheld unless all three drivers are available. Latest CFTC managed-money
    positioning is attached as a separate weekly context field, not a directional
    trigger.
- Chief Intelligence includes macro asset context and an importance-weighted
  news sentiment tone. News sentiment is explicitly not treated as a directional
  signal. Existing directional probabilities remain generated by the technical,
  regime and direction-model vote.
- Point-in-time release visibility remains governed by `published_at` and
  `received_at`; no agent should see a release before it was ingested and
  considered public.

## Recurring ingestion

Two systemd timers are supplied:

- `aat-market-news-sync.timer`: fetches news every 15 minutes for
  BTC/USD, ETH/USD, EUR/USD, GBP/USD, USD/JPY and XAU/USD.
- `aat-market-macro-sync.timer`: refreshes FRED series and the FOMC calendar
  daily at 06:15 UTC.

The units expect the checkout at `/opt/aat`, a working `uv` installation,
and `DATABASE_URL` in `/opt/aat/.env`. These unit files are deployment
artifacts; adding them to Git does not install or activate them on a server.

Install from the checkout at /opt/aat as root on the target Linux host:

```bash
cd /opt/aat
sudo bash scripts/install_market_intel_timers.sh
```

The required environment variable is DATABASE_URL in /opt/aat/.env.
FRED_API_KEY is optional and enables ALFRED vintage-aware history. CFTC_APP_TOKEN
is optional; the public CFTC endpoint works without it.

Check operation with:

```bash
systemctl list-timers 'aat-market-*'
journalctl -u aat-market-news-sync.service -n 100 --no-pager
journalctl -u aat-market-macro-sync.service -n 100 --no-pager
```

## Explicit limitations / next integrations

- Official US, Japan, ECB, BOE, ONS and Eurostat calendars are connected. The Eurostat parser retains dataset codes and reference periods; all-day entries are not assigned invented release minutes. Actual-value and market-consensus source ingestion remains a separate integration; the downstream point-in-time result contract and surprise calculation are implemented, but no provider is marked connected.
- The UK and Japan series are short-term rate proxies, not official policy-rate
  target series. They must be labeled as proxies in every report.
- News coverage uses Google News RSS queries; source-quality scoring and
  primary-source verification remain necessary before using a headline to affect
  risk.
- Gold ETF flows and World Gold Council supply/demand datasets are not yet
  ingested as structured time series. CFTC positioning is weekly and should be
  treated as slower positioning context, not an intraday trigger.
- No news or macro component is authorized to create, approve or submit an order.
- Calendar parsers and timezone conversion are covered by automated CI. The timer
  invokes the official-calendar sync command, but repository changes do not install
  or activate systemd timers on a production host.

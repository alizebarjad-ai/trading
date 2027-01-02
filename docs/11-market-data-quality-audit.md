# Market-data quality audit (read-only)

This runbook audits the local PostgreSQL market store before any strategy result is treated as evidence. It is intentionally read-only. It does not repair, interpolate, delete, or backfill rows.

Run against the user's local `aat_dev` database with the existing `aat` role. The schema assumptions below match the market-history inventory path: `market_data.bars` joined to `market_data.instruments` by `instrument_id`; bar identity includes `ts`, `timeframe`, and `source`.

## 1. Coverage inventory

```sql
SELECT
    lower(i.venue) AS venue,
    i.symbol,
    i.asset_class,
    b.timeframe,
    b.source,
    COUNT(*) AS bars,
    MIN(b.ts) AS first_bar,
    MAX(b.ts) AS last_bar,
    COUNT(DISTINCT b.ts) AS distinct_timestamps,
    COUNT(*) - COUNT(DISTINCT b.ts) AS duplicate_timestamp_rows
FROM market_data.bars AS b
JOIN market_data.instruments AS i
  ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, i.asset_class, b.timeframe, b.source
ORDER BY lower(i.venue), i.symbol, b.timeframe, b.source;
```

Do not compare counts across venues as if they were the same feed. In particular, keep `yahoo` and `forexer` as separate instrument histories. The deep audit also reports first/last receipt timestamps, maximum receipt delay relative to the bar timestamp, missing receipt timestamps, and receipt-before-bar-close anomalies.

## 2. Structural OHLCV checks

```sql
SELECT
    lower(i.venue) AS venue,
    i.symbol,
    b.timeframe,
    b.source,
    COUNT(*) FILTER (
        WHERE b.open <= 0 OR b.high <= 0 OR b.low <= 0 OR b.close <= 0
    ) AS non_positive_prices,
    COUNT(*) FILTER (
        WHERE b.high < GREATEST(b.open, b.close)
           OR b.low > LEAST(b.open, b.close)
           OR b.high < b.low
    ) AS invalid_ohlc_relationships,
    COUNT(*) FILTER (WHERE b.volume < 0) AS negative_volume_rows,
    COUNT(*) FILTER (
        WHERE b.open IS NULL OR b.high IS NULL OR b.low IS NULL OR b.close IS NULL
    ) AS null_ohlc_rows
FROM market_data.bars AS b
JOIN market_data.instruments AS i
  ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, b.timeframe, b.source
ORDER BY lower(i.venue), i.symbol, b.timeframe, b.source;
```

A zero count is expected for all four error classes. Null volume is not automatically an error because some providers do not supply meaningful volume for OTC FX/CFD instruments.

## 3. Duplicate identity check

```sql
SELECT
    lower(i.venue) AS venue,
    i.symbol,
    b.timeframe,
    b.source,
    b.ts,
    COUNT(*) AS rows_at_identity
FROM market_data.bars AS b
JOIN market_data.instruments AS i
  ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, b.timeframe, b.source, b.ts
HAVING COUNT(*) > 1
ORDER BY rows_at_identity DESC, b.ts
LIMIT 500;
```

Do not deduplicate automatically. First determine whether the table's uniqueness key includes source and whether duplicate rows represent conflicting payloads.

## 4. Gap candidates

The following query reports large timestamp gaps, but deliberately does not call them missing candles. FX/CFD markets close over weekends and holidays; session boundaries and provider outages also create legitimate gaps. Review the timestamps against the instrument's trading calendar before classifying a gap as a defect.

```sql
WITH intervals AS (
    SELECT *
    FROM (VALUES
        ('1m',  INTERVAL '1 minute'),
        ('5m',  INTERVAL '5 minutes'),
        ('15m', INTERVAL '15 minutes'),
        ('30m', INTERVAL '30 minutes'),
        ('1h',  INTERVAL '1 hour'),
        ('4h',  INTERVAL '4 hours'),
        ('1d',  INTERVAL '1 day')
    ) AS x(timeframe, expected_step)
),
ordered AS (
    SELECT
        lower(i.venue) AS venue,
        i.symbol,
        b.timeframe,
        b.source,
        b.ts,
        LAG(b.ts) OVER (
            PARTITION BY b.instrument_id, b.timeframe, b.source
            ORDER BY b.ts
        ) AS previous_ts
    FROM market_data.bars AS b
    JOIN market_data.instruments AS i
      ON i.instrument_id = b.instrument_id
)
SELECT
    o.venue,
    o.symbol,
    o.timeframe,
    o.source,
    o.previous_ts,
    o.ts AS next_ts,
    o.ts - o.previous_ts AS elapsed,
    x.expected_step,
    FLOOR(EXTRACT(EPOCH FROM (o.ts - o.previous_ts))
          / EXTRACT(EPOCH FROM x.expected_step))::bigint - 1 AS approximate_intervening_bars,
    CASE
        WHEN o.ts - o.previous_ts >= INTERVAL '48 hours'
            THEN 'weekend_or_long_closure_review'
        ELSE 'session_or_data_gap_review'
    END AS review_class
FROM ordered AS o
JOIN intervals AS x ON x.timeframe = o.timeframe
WHERE o.previous_ts IS NOT NULL
  AND o.ts - o.previous_ts > x.expected_step * 1.5
ORDER BY o.ts - o.previous_ts DESC
LIMIT 2000;
```

The `approximate_intervening_bars` value is only elapsed-time arithmetic. It is not a count of truly missing tradable bars and must not be used as a completeness percentage.

## 5. What can be concluded from the current inventory

The observed first/last timestamps and row counts are coverage facts, not proof of continuity. Current Forexer history shows:

- EURUSD: M1 from 2025-01-02; M5 from 2025-08-20; M15 from 2022-12-05; M30 from 2018-10-30; H1/H4/D1 from 2010.
- GBPUSD: M1 from 2026-09-21; M5 from 2025-08-15; M15 from 2022-11-22; M30 from 2018-11-07; H1/H4/D1 from 2010.
- USDJPY: M1 from 2026-09-21; M5 from 2025-08-20; M15 from 2022-11-23; M30 from 2018-11-04; H1/H4/D1 from 2010.
- XAUUSD: M1 from 2026-09-16; M5 from 2025-07-28; M15 from 2022-09-16; M30 from 2018-06-01. H1/H4/D1 are absent from the reported inventory.

The EURUSD M1 probe for 2010-01-04 through 2010-01-11 returned one raw MT5 rate, zero closed bars, and zero inserts. This is evidence that the tested request did not yield usable M1 history, not proof that the broker has no M1 history for every date or symbol.

## 6. Backtest admission rules

A dataset is not admitted to strategy evaluation merely because it has rows.

1. Preserve venue and source identity. Never silently substitute Yahoo bars for Forexer bars or vice versa.
2. Require an explicit venue when a canonical symbol exists at multiple venues.
3. Record the exact instrument, timeframe, date range, source, and data snapshot/version with every run.
4. Require the structural checks above to pass; review duplicate identities and large gap candidates.
5. For FX/CFD, distinguish price-bar history from executable bid/ask history. MT5 OHLC bars and their raw `spread_points` do not reconstruct historical bid/ask.
6. Forexer commission remains unknown and imported cost metadata remains unverified. Do not silently model unknown commission as zero.
7. Do not use a backtest as paper/live approval. Historical spread coverage, commission, slippage, swap treatment, and venue-specific execution assumptions need separate verification.

## 7. Operational sequencing

- Do not launch another 2010 M1 bulk export based on the single empty probe.
- Keep the existing Yahoo data unchanged.
- Audit the stored Forexer series with sections 1–4 before attempting gap repair or additional exports.
- For XAUUSD, probe H1, H4, and D1 independently over a short recent range before any historical bulk request.
- Only after the local audit output is reviewed should we choose bounded backfill ranges. The exporter is idempotent for already-ingested bars, but rerunning a large range is still unnecessary work.


## 8. Historical spread provenance and coverage

The deep audit script also groups market_data.spreads by venue, symbol, source and schema version. It reports observation count and timestamp coverage, unknown legacy provenance, missing bid/ask or spread values, crossed quotes, and the observed spread-bps range.

Interpretation rules:

- Rows with source IS NULL or version IS NULL are legacy observations with incomplete provenance. Do not assign them to Forexer or another provider by inference.
- A spread observation is not automatically an executable quote. Confirm whether bid/ask were captured together, the source, the receive timestamp, and the market session.
- spread_bps is not a substitute for commission, swap, slippage or market impact.
- Missing market_data.spreads means the schema is not present in the inspected database; it is not evidence that the venue had no historical spread.

## 9. Broker specification and cost coverage

When migrations 0020 and 0024 are present, the deep audit reports versioned broker specification and cost coverage from market_data.instrument_specs and market_data.instrument_costs.

For specifications, review verified versus unverified versions, effective/received windows, missing tick-value fields, incomplete volume bounds and required contract fields. For costs, review verified versus unverified versions and missing commission/swap components.

A row marked verified = false is not broker-validated. NULL commission or swap is unknown, never zero. A current snapshot must not be extrapolated across earlier historical bars. An absent table is reported as unavailable by the psql script; do not apply a migration merely to make the audit query run.

The audit is read-only. It does not import MT5 specifications, update effective windows, fill missing values, or change existing observations.

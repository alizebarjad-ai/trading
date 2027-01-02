\echo '=== 1. Dataset scope and coverage ==='
SELECT
    lower(i.venue) AS venue,
    i.symbol,
    i.asset_class,
    b.timeframe,
    b.source,
    COUNT(*) AS bars,
    MIN(b.ts) AS first_bar,
    MAX(b.ts) AS last_bar,
    MIN(b.received_at) AS first_received_at,
    MAX(b.received_at) AS last_received_at,
    MAX(b.received_at - b.ts) AS maximum_receipt_delay,
    COUNT(*) FILTER (WHERE b.received_at IS NULL) AS missing_received_at_rows,
    COUNT(*) FILTER (WHERE b.received_at < b.ts) AS received_before_bar_close_rows,
    COUNT(DISTINCT b.ts) AS distinct_timestamps,
    COUNT(*) - COUNT(DISTINCT b.ts) AS duplicate_timestamp_rows
FROM market_data.bars b
JOIN market_data.instruments i ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, i.asset_class, b.timeframe, b.source
ORDER BY lower(i.venue), i.symbol, b.timeframe, b.source;

\echo '=== 2. Structural OHLCV validation ==='
SELECT
    lower(i.venue) AS venue, i.symbol, b.timeframe, b.source,
    COUNT(*) FILTER (WHERE b.open IS NULL OR b.high IS NULL OR b.low IS NULL OR b.close IS NULL) AS null_ohlc,
    COUNT(*) FILTER (WHERE b.open <= 0 OR b.high <= 0 OR b.low <= 0 OR b.close <= 0) AS non_positive_prices,
    COUNT(*) FILTER (WHERE b.high < GREATEST(b.open,b.close)
                       OR b.low > LEAST(b.open,b.close)
                       OR b.high < b.low) AS invalid_ohlc,
    COUNT(*) FILTER (WHERE b.volume IS NULL) AS null_volume,
    COUNT(*) FILTER (WHERE b.volume < 0) AS negative_volume
FROM market_data.bars b
JOIN market_data.instruments i ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, b.timeframe, b.source
ORDER BY lower(i.venue), i.symbol, b.timeframe, b.source;

\echo '=== 3. Duplicate timestamp identities ==='
SELECT lower(i.venue) AS venue, i.symbol, b.timeframe, b.source, b.ts,
       COUNT(*) AS rows_at_timestamp
FROM market_data.bars b
JOIN market_data.instruments i ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, b.timeframe, b.source, b.ts
HAVING COUNT(*) > 1
ORDER BY rows_at_timestamp DESC, b.ts
LIMIT 500;

\echo '=== 4. Full gap counts by series (not limited to the detail sample) ==='
WITH steps(timeframe, expected_step) AS (
    VALUES ('1m', INTERVAL '1 minute'), ('5m', INTERVAL '5 minutes'),
           ('15m', INTERVAL '15 minutes'), ('30m', INTERVAL '30 minutes'),
           ('1h', INTERVAL '1 hour'), ('4h', INTERVAL '4 hours'),
           ('1d', INTERVAL '1 day')
),
ordered AS (
    SELECT b.instrument_id, lower(i.venue) AS venue, i.symbol, b.timeframe, b.source, b.ts,
           LAG(b.ts) OVER (PARTITION BY b.instrument_id,b.timeframe,b.source ORDER BY b.ts) AS prev_ts
    FROM market_data.bars b
    JOIN market_data.instruments i ON i.instrument_id = b.instrument_id
)
SELECT o.venue,o.symbol,o.timeframe,o.source,
       COUNT(*) FILTER (WHERE o.ts-o.prev_ts > s.expected_step*1.5) AS gap_intervals,
       COUNT(*) FILTER (WHERE o.ts-o.prev_ts >= INTERVAL '48 hours') AS closures_48h_or_more,
       MAX(o.ts-o.prev_ts) FILTER (WHERE o.prev_ts IS NOT NULL) AS maximum_elapsed
FROM ordered o JOIN steps s ON s.timeframe=o.timeframe
WHERE o.prev_ts IS NOT NULL
GROUP BY o.venue,o.symbol,o.timeframe,o.source
ORDER BY gap_intervals DESC, o.venue,o.symbol,o.timeframe;

\echo '=== 5. Largest timestamp gaps for manual session-calendar review ==='
WITH steps(timeframe, expected_step) AS (
    VALUES ('1m', INTERVAL '1 minute'), ('5m', INTERVAL '5 minutes'),
           ('15m', INTERVAL '15 minutes'), ('30m', INTERVAL '30 minutes'),
           ('1h', INTERVAL '1 hour'), ('4h', INTERVAL '4 hours'),
           ('1d', INTERVAL '1 day')
),
ordered AS (
    SELECT b.instrument_id, lower(i.venue) AS venue, i.symbol, b.timeframe, b.source, b.ts,
           LAG(b.ts) OVER (PARTITION BY b.instrument_id,b.timeframe,b.source ORDER BY b.ts) AS prev_ts
    FROM market_data.bars b
    JOIN market_data.instruments i ON i.instrument_id=b.instrument_id
)
SELECT o.venue,o.symbol,o.timeframe,o.source,o.prev_ts,o.ts AS next_ts,
       o.ts-o.prev_ts AS elapsed,
       CASE WHEN o.ts-o.prev_ts >= INTERVAL '48 hours'
            THEN 'weekend_holiday_or_long_closure_review'
            ELSE 'possible_missing_session_bars_review' END AS review_class
FROM ordered o JOIN steps s ON s.timeframe=o.timeframe
WHERE o.prev_ts IS NOT NULL AND o.ts-o.prev_ts > s.expected_step*1.5
ORDER BY o.ts-o.prev_ts DESC
LIMIT 1000;

\echo '=== 6. Large close-to-close return candidates (review only; thresholds are triage heuristics) ==='
WITH returns AS (
    SELECT lower(i.venue) AS venue, i.symbol, i.asset_class, b.timeframe, b.source, b.ts,
           b.close,
           LAG(b.close) OVER (PARTITION BY b.instrument_id,b.timeframe,b.source ORDER BY b.ts) AS prev_close
    FROM market_data.bars b
    JOIN market_data.instruments i ON i.instrument_id=b.instrument_id
)
SELECT venue,symbol,asset_class,timeframe,source,ts,prev_close,close,
       ROUND(((close/NULLIF(prev_close,0))-1)*100,4) AS close_return_pct
FROM returns
WHERE prev_close > 0
  AND ABS((close/prev_close)-1) >
      CASE
        WHEN lower(asset_class) IN ('forex','fx') THEN 0.02
        WHEN lower(asset_class) IN ('gold','commodity') OR symbol ILIKE '%XAU%' THEN 0.05
        WHEN lower(asset_class) IN ('crypto','cryptocurrency') THEN 0.15
        ELSE 0.20
      END
ORDER BY ABS((close/prev_close)-1) DESC
LIMIT 1000;

\echo '=== 7. Data-source and instrument inventory ==='
SELECT lower(i.venue) AS venue, i.symbol, i.asset_class, i.tradable,
       i.base_ccy, i.quote_ccy, i.venue_symbol,
       COUNT(DISTINCT b.source) AS source_count,
       STRING_AGG(DISTINCT b.source, ', ' ORDER BY b.source) AS sources
FROM market_data.instruments i
LEFT JOIN market_data.bars b ON b.instrument_id=i.instrument_id
GROUP BY lower(i.venue),i.symbol,i.asset_class,i.tradable,i.base_ccy,i.quote_ccy,i.venue_symbol
ORDER BY lower(i.venue),i.symbol;

\echo '=== READ ONLY: this script does not insert, update, delete, or alter data. ==='

\echo '=== 8. Historical spread coverage and provenance ==='
SELECT
    to_regclass('market_data.spreads') IS NOT NULL
    AND EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'market_data' AND table_name = 'spreads' AND column_name = 'source'
    )
    AND EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'market_data' AND table_name = 'spreads' AND column_name = 'version'
    ) AS has_spread_provenance \gset
\if :has_spread_provenance
SELECT lower(i.venue) AS venue, i.symbol, s.source, s.version,
       COUNT(*) AS observations,
       MIN(s.ts) AS first_observation,
       MAX(s.ts) AS last_observation,
       MAX(s.received_at) AS latest_received_at,
       COUNT(*) FILTER (WHERE s.source IS NULL) AS unknown_source_rows,
       COUNT(*) FILTER (WHERE s.version IS NULL) AS unknown_version_rows,
       COUNT(*) FILTER (WHERE s.bid IS NULL OR s.ask IS NULL) AS missing_bid_ask_rows,
       COUNT(*) FILTER (WHERE s.spread_bps IS NULL) AS missing_spread_bps_rows,
       COUNT(*) FILTER (WHERE s.bid IS NOT NULL AND s.ask IS NOT NULL AND s.ask < s.bid)
           AS crossed_bid_ask_rows,
       MIN(s.spread_bps) AS minimum_spread_bps,
       AVG(s.spread_bps) AS average_spread_bps,
       MAX(s.spread_bps) AS maximum_spread_bps
FROM market_data.spreads s
JOIN market_data.instruments i ON i.instrument_id = s.instrument_id
GROUP BY lower(i.venue), i.symbol, s.source, s.version
ORDER BY lower(i.venue), i.symbol, s.source, s.version;
\else
\echo 'market_data.spreads or its provenance columns are absent; spread provenance coverage is unavailable until migration 0024 is present.'
\endif

\echo '=== 9. Broker instrument-specification coverage ==='
SELECT to_regclass('market_data.instrument_specs') IS NOT NULL AS has_specs \gset
\if :has_specs
SELECT lower(i.venue) AS venue, i.symbol, s.source,
       COUNT(*) AS specification_versions,
       COUNT(*) FILTER (WHERE s.verified) AS verified_versions,
       COUNT(*) FILTER (WHERE NOT s.verified) AS unverified_versions,
       MIN(s.effective_from) AS earliest_effective_from,
       MAX(s.effective_from) AS latest_effective_from,
       MAX(s.received_at) AS latest_received_at,
       COUNT(*) FILTER (WHERE s.tick_value_profit IS NULL OR s.tick_value_loss IS NULL)
           AS missing_tick_value_versions,
       COUNT(*) FILTER (WHERE s.volume_min IS NULL OR s.volume_max IS NULL)
           AS incomplete_volume_bounds_versions,
       COUNT(*) FILTER (WHERE s.contract_size IS NULL OR s.tick_size IS NULL OR s.volume_step IS NULL)
           AS incomplete_required_spec_versions
FROM market_data.instrument_specs s
JOIN market_data.instruments i ON i.instrument_id = s.instrument_id
GROUP BY lower(i.venue), i.symbol, s.source
ORDER BY lower(i.venue), i.symbol, s.source;
\else
\echo 'market_data.instrument_specs is absent; broker-spec coverage cannot be audited until migration 0020 is applied.'
\endif

\echo '=== 10. Broker commission and financing coverage ==='
SELECT to_regclass('market_data.instrument_costs') IS NOT NULL AS has_costs \gset
\if :has_costs
SELECT lower(i.venue) AS venue, i.symbol, c.source,
       COUNT(*) AS cost_versions,
       COUNT(*) FILTER (WHERE c.verified) AS verified_versions,
       COUNT(*) FILTER (WHERE NOT c.verified) AS unverified_versions,
       MIN(c.effective_from) AS earliest_effective_from,
       MAX(c.effective_from) AS latest_effective_from,
       MAX(c.received_at) AS latest_received_at,
       COUNT(*) FILTER (
           WHERE c.commission_value IS NULL OR c.commission_currency IS NULL
              OR c.commission_basis IS NULL OR c.commission_side IS NULL
       ) AS incomplete_commission_versions,
       COUNT(*) FILTER (
           WHERE c.swap_long IS NULL OR c.swap_short IS NULL OR c.swap_mode IS NULL
       ) AS incomplete_swap_versions,
       COUNT(*) FILTER (WHERE c.commission_value IS NULL) AS unknown_commission_versions,
       COUNT(*) FILTER (WHERE c.swap_long IS NULL OR c.swap_short IS NULL)
           AS unknown_swap_versions
FROM market_data.instrument_costs c
JOIN market_data.instruments i ON i.instrument_id = c.instrument_id
GROUP BY lower(i.venue), i.symbol, c.source
ORDER BY lower(i.venue), i.symbol, c.source;
\else
\echo 'market_data.instrument_costs is absent; broker-cost coverage cannot be audited until migration 0020 is applied.'
\endif

\echo '=== READ ONLY: this script does not insert, update, delete, or alter data. ==='

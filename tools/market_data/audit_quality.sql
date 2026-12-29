\echo '=== Coverage by venue / symbol / timeframe / source ==='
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
JOIN market_data.instruments AS i ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, i.asset_class, b.timeframe, b.source
ORDER BY lower(i.venue), i.symbol, b.timeframe, b.source;

\echo '=== Structural OHLCV anomalies ==='
SELECT
    lower(i.venue) AS venue,
    i.symbol,
    b.timeframe,
    b.source,
    COUNT(*) FILTER (WHERE b.open <= 0 OR b.high <= 0 OR b.low <= 0 OR b.close <= 0) AS non_positive_prices,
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
JOIN market_data.instruments AS i ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, b.timeframe, b.source
ORDER BY lower(i.venue), i.symbol, b.timeframe, b.source;

\echo '=== Duplicate identities (if any) ==='
SELECT
    lower(i.venue) AS venue,
    i.symbol,
    b.timeframe,
    b.source,
    b.ts,
    COUNT(*) AS rows_at_identity
FROM market_data.bars AS b
JOIN market_data.instruments AS i ON i.instrument_id = b.instrument_id
GROUP BY lower(i.venue), i.symbol, b.timeframe, b.source, b.ts
HAVING COUNT(*) > 1
ORDER BY rows_at_identity DESC, b.ts
LIMIT 500;

\echo '=== Large timestamp-gap candidates (review calendar before classifying) ==='
WITH intervals AS (
    SELECT * FROM (VALUES
        ('1m', INTERVAL '1 minute'),
        ('5m', INTERVAL '5 minutes'),
        ('15m', INTERVAL '15 minutes'),
        ('30m', INTERVAL '30 minutes'),
        ('1h', INTERVAL '1 hour'),
        ('4h', INTERVAL '4 hours'),
        ('1d', INTERVAL '1 day')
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
    JOIN market_data.instruments AS i ON i.instrument_id = b.instrument_id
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
    FLOOR(
        EXTRACT(EPOCH FROM (o.ts - o.previous_ts))
        / EXTRACT(EPOCH FROM x.expected_step)
    )::bigint - 1 AS approximate_intervening_bars,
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

\echo '=== End of read-only audit. No rows were changed. ==='

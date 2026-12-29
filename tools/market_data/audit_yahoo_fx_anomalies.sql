\echo '=== Yahoo FX daily OHLC anomaly counts ==='
WITH flagged AS (
    SELECT
        i.symbol,
        b.timeframe,
        b.ts,
        b.open,
        b.high,
        b.low,
        b.close,
        b.volume,
        (b.open <= 0 OR b.high <= 0 OR b.low <= 0 OR b.close <= 0) AS non_positive_price,
        (b.high < GREATEST(b.open, b.close)) AS high_below_body,
        (b.low > LEAST(b.open, b.close)) AS low_above_body,
        (b.high < b.low) AS high_below_low
    FROM market_data.bars AS b
    JOIN market_data.instruments AS i ON i.instrument_id = b.instrument_id
    WHERE lower(i.venue) = 'yahoo'
      AND i.symbol IN ('EUR-USD', 'GBP-USD', 'USD-JPY')
      AND b.timeframe = '1d'
)
SELECT
    symbol,
    COUNT(*) FILTER (WHERE non_positive_price) AS non_positive_price_rows,
    COUNT(*) FILTER (WHERE high_below_body) AS high_below_body_rows,
    COUNT(*) FILTER (WHERE low_above_body) AS low_above_body_rows,
    COUNT(*) FILTER (WHERE high_below_low) AS high_below_low_rows,
    COUNT(*) FILTER (
        WHERE non_positive_price OR high_below_body OR low_above_body OR high_below_low
    ) AS total_flagged_rows
FROM flagged
GROUP BY symbol
ORDER BY symbol;

\echo '=== Exact Yahoo FX daily rows requiring review ==='
WITH flagged AS (
    SELECT
        lower(i.venue) AS venue,
        i.symbol,
        b.timeframe,
        b.source,
        b.ts,
        b.open,
        b.high,
        b.low,
        b.close,
        b.volume,
        (b.open <= 0 OR b.high <= 0 OR b.low <= 0 OR b.close <= 0) AS non_positive_price,
        (b.high < GREATEST(b.open, b.close)) AS high_below_body,
        (b.low > LEAST(b.open, b.close)) AS low_above_body,
        (b.high < b.low) AS high_below_low
    FROM market_data.bars AS b
    JOIN market_data.instruments AS i ON i.instrument_id = b.instrument_id
    WHERE lower(i.venue) = 'yahoo'
      AND i.symbol IN ('EUR-USD', 'GBP-USD', 'USD-JPY')
      AND b.timeframe = '1d'
)
SELECT *
FROM flagged
WHERE non_positive_price OR high_below_body OR low_above_body OR high_below_low
ORDER BY symbol, ts
LIMIT 1000;

\echo '=== End of read-only Yahoo FX anomaly detail. No rows were changed. ==='

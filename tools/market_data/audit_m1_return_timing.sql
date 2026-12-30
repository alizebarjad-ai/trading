\set ON_ERROR_STOP on
\pset pager off
\echo '=== 1. M1 close-return candidates with actual elapsed time ==='
WITH ordered AS (
    SELECT lower(i.venue) AS venue, i.symbol, b.instrument_id, b.timeframe, b.source,
           b.ts, b.close,
           LAG(b.ts) OVER w AS prev_ts,
           LAG(b.close) OVER w AS prev_close
    FROM market_data.bars b
    JOIN market_data.instruments i ON i.instrument_id=b.instrument_id
    WHERE lower(i.venue)='forexer'
      AND i.symbol IN ('EUR-USD','GBP-USD','USD-JPY','XAU-USD')
      AND b.timeframe='1m'
      AND b.source='forexer_mt5_history'
    WINDOW w AS (PARTITION BY b.instrument_id,b.timeframe,b.source ORDER BY b.ts)
)
SELECT symbol, prev_ts, ts, EXTRACT(EPOCH FROM (ts-prev_ts))::bigint AS elapsed_seconds,
       prev_close, close,
       ROUND(((close/NULLIF(prev_close,0))-1)*100,5) AS close_return_pct,
       CASE
         WHEN ts-prev_ts = INTERVAL '1 minute' THEN 'adjacent_1m_bar'
         WHEN ts-prev_ts > INTERVAL '1 minute' THEN 'gap_between_bars_not_one_minute_return'
         ELSE 'unexpected_timestamp_order'
       END AS classification
FROM ordered
WHERE prev_close > 0
  AND ABS((close/prev_close)-1) >= 0.01
ORDER BY ABS((close/prev_close)-1) DESC
LIMIT 500;

\echo '=== 2. Inspect exact historical windows around previously flagged M1 events ==='
WITH targets(symbol, local_day, local_time) AS (
    VALUES
      ('GBP-USD', DATE '2016-06-24', TIME '03:48:00'),
      ('GBP-USD', DATE '2016-10-07', TIME '02:38:00'),
      ('GBP-USD', DATE '2016-10-07', TIME '02:44:00'),
      ('USD-JPY', DATE '2016-06-24', TIME '07:14:00'),
      ('USD-JPY', DATE '2011-10-31', TIME '04:56:00')
),
matched AS (
    SELECT t.symbol,t.local_day,t.local_time,
           (t.local_day+t.local_time) AS target_local_ts
    FROM targets t
)
SELECT m.symbol,m.target_local_ts,b.ts,b.open,b.high,b.low,b.close,b.volume,
       EXTRACT(EPOCH FROM (b.ts-m.target_local_ts))::bigint AS seconds_from_target
FROM matched m
JOIN market_data.instruments i
  ON i.symbol=m.symbol AND lower(i.venue)='forexer'
JOIN market_data.bars b
  ON b.instrument_id=i.instrument_id
 AND b.timeframe='1m'
 AND b.source='forexer_mt5_history'
 AND b.ts >= (m.target_local_ts - INTERVAL '5 minutes')
 AND b.ts <= (m.target_local_ts + INTERVAL '5 minutes')
ORDER BY m.symbol,m.target_local_ts,b.ts;

\echo '=== 3. Count true adjacent M1 extreme moves by symbol ==='
WITH ordered AS (
    SELECT i.symbol,b.ts,b.close,
           LAG(b.ts) OVER w AS prev_ts,
           LAG(b.close) OVER w AS prev_close
    FROM market_data.bars b
    JOIN market_data.instruments i ON i.instrument_id=b.instrument_id
    WHERE lower(i.venue)='forexer'
      AND i.symbol IN ('EUR-USD','GBP-USD','USD-JPY','XAU-USD')
      AND b.timeframe='1m'
      AND b.source='forexer_mt5_history'
    WINDOW w AS (PARTITION BY b.instrument_id ORDER BY b.ts)
)
SELECT symbol,
       COUNT(*) FILTER (WHERE ts-prev_ts=INTERVAL '1 minute' AND ABS(close/NULLIF(prev_close,0)-1)>=0.01) AS adjacent_moves_ge_1pct,
       COUNT(*) FILTER (WHERE ts-prev_ts=INTERVAL '1 minute' AND ABS(close/NULLIF(prev_close,0)-1)>=0.005) AS adjacent_moves_ge_0_5pct,
       COUNT(*) FILTER (WHERE ts-prev_ts>INTERVAL '1 minute' AND ABS(close/NULLIF(prev_close,0)-1)>=0.01) AS gap_spanning_moves_ge_1pct,
       MAX(ts-prev_ts) AS max_elapsed_between_rows
FROM ordered
WHERE prev_close>0
GROUP BY symbol
ORDER BY symbol;

\echo '=== READ ONLY: no database rows or schema objects are modified. ==='

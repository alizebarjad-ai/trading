"""Feature matrix shared by training and live prediction.

Every feature at bar t uses only bars up to and including t (no look-ahead).
`fwd_ret` is the label source (next bar's return) and is only used in training.
"""

from __future__ import annotations

import polars as pl
from aat_data.canonical import Bar

FEATURE_COLUMNS: list[str] = [
    "ret_1",
    "ret_5",
    "ret_10",
    "ret_20",
    "sma_gap",
    "ema_gap",
    "atr_pct",
    "vol_20",
    "range_pct",
    "vol_ratio",
    "rsi_14",
    "macd_hist",
    "bb_width",
    "ret_1_x_vol",
    "momentum_5",
    "vol_change",
    "high_low_ratio",
]

REGIME_FEATURES: list[str] = ["ret_1", "vol_20"]


def feature_frame(bars: list[Bar]) -> pl.DataFrame:
    """One row per closed bar with causal features (warm-up rows contain nulls)."""
    if not bars:
        return pl.DataFrame()
    ordered = sorted(bars, key=lambda b: b.ts)
    df = pl.DataFrame(
        {
            "ts": [b.ts for b in ordered],
            "high": [float(b.high) for b in ordered],
            "low": [float(b.low) for b in ordered],
            "close": [float(b.close) for b in ordered],
            "volume": [float(b.volume) if b.volume is not None else 0.0 for b in ordered],
        }
    )
    df = df.with_columns(
        (pl.col("close") / pl.col("close").shift(1) - 1.0).alias("ret_1"),
        (pl.col("close") / pl.col("close").shift(5) - 1.0).alias("ret_5"),
        (pl.col("close") / pl.col("close").shift(10) - 1.0).alias("ret_10"),
        pl.col("close").rolling_mean(window_size=20).alias("_sma_20"),
        pl.col("close").ewm_mean(span=20, adjust=False).alias("_ema_20"),
        pl.max_horizontal(
            pl.col("high") - pl.col("low"),
            (pl.col("high") - pl.col("close").shift(1)).abs(),
            (pl.col("low") - pl.col("close").shift(1)).abs(),
        )
        .rolling_mean(window_size=14)
        .alias("_atr_14"),
    )
    df = df.with_columns(
        (pl.col("close") / pl.col("_sma_20") - 1.0).alias("sma_gap"),
        (pl.col("close") / pl.col("_ema_20") - 1.0).alias("ema_gap"),
        (pl.col("_atr_14") / pl.col("close")).alias("atr_pct"),
        pl.col("ret_1").rolling_std(window_size=20).alias("vol_20"),
        ((pl.col("high") - pl.col("low")) / pl.col("close")).alias("range_pct"),
        # Some venues (e.g. Yahoo FX) report no volume: use the neutral ratio 1.0
        # instead of null so the model still gets rows for those instruments.
        pl.when(pl.col("volume").rolling_mean(window_size=20) > 0)
        .then(pl.col("volume") / pl.col("volume").rolling_mean(window_size=20))
        .otherwise(1.0)
        .alias("vol_ratio"),
    )
    # Added features: 20-bar return, RSI(14), MACD histogram and Bollinger width.
    delta = pl.col("close") - pl.col("close").shift(1)
    df = df.with_columns(
        (pl.col("close") / pl.col("close").shift(20) - 1.0).alias("ret_20"),
        pl.col("close").ewm_mean(span=12, adjust=False).alias("_ema12"),
        pl.col("close").ewm_mean(span=26, adjust=False).alias("_ema26"),
        pl.col("close").rolling_std(window_size=20).alias("_bb_std"),
        pl.when(delta > 0).then(delta).otherwise(0.0).rolling_mean(window_size=14).alias("_gain14"),
        pl.when(delta < 0).then(-delta).otherwise(0.0).rolling_mean(window_size=14).alias("_loss14"),
    )
    rsi_expr = (
        pl.when(pl.col("_loss14").is_null() | pl.col("_gain14").is_null())
        .then(pl.lit(None, dtype=pl.Float64))
        .when(pl.col("_loss14") == 0)
        .then(pl.when(pl.col("_gain14") == 0).then(50.0).otherwise(100.0))
        .otherwise(100.0 - 100.0 / (1.0 + pl.col("_gain14") / pl.col("_loss14")))
    )
    df = df.with_columns(
        rsi_expr.alias("rsi_14"),
        (pl.col("_ema12") - pl.col("_ema26")).alias("_macd"),
        (pl.col("_bb_std") / pl.col("_sma_20")).alias("bb_width"),
    )
    df = df.with_columns(
        pl.col("_macd").ewm_mean(span=9, adjust=False).alias("_macd_signal"),
    )
    df = df.with_columns((pl.col("_macd") - pl.col("_macd_signal")).alias("macd_hist"))
    # Additional features: interactions, multi-timeframe momentum, vol change.
    df = df.with_columns(
        (pl.col("ret_1") * pl.col("vol_20")).alias("ret_1_x_vol"),
        (pl.col("close") / pl.col("close").shift(5) - 1.0).alias("momentum_5"),
        (pl.col("vol_20") / pl.col("vol_20").shift(5) - 1.0).alias("vol_change"),
        (pl.col("high") / pl.col("low")).alias("high_low_ratio"),
    )
    df = df.drop(
        [
            "_sma_20",
            "_ema_20",
            "_atr_14",
            "_ema12",
            "_ema26",
            "_bb_std",
            "_gain14",
            "_loss14",
            "_macd",
            "_macd_signal",
        ]
    )
    df = df.with_columns((pl.col("close").shift(-1) / pl.col("close") - 1.0).alias("fwd_ret"))
    return df

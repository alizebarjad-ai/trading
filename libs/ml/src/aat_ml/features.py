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
    "sma_gap",
    "ema_gap",
    "atr_pct",
    "vol_20",
    "range_pct",
    "vol_ratio",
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
    df = df.with_columns((pl.col("close").shift(-1) / pl.col("close") - 1.0).alias("fwd_ret"))
    return df.drop(["_sma_20", "_ema_20", "_atr_14"])

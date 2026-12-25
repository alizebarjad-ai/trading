"""Feature store writer and the first technical feature set (docs/02 §4, docs/08 Phase 1)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import polars as pl
from sqlalchemy import Engine, text

from aat_data.canonical import Bar

FEATURE_SET_NAME = "technical_v1"
FEATURE_SET_VERSION = 1
DEFINITIONS: dict[str, str] = {
    "return_1": "close / close[-1] - 1",
    "sma_20": "rolling_mean(close, 20)",
    "ema_20": "ewm_mean(close, span=20)",
    "atr_14": "rolling_mean(true_range, 14)",
    "vol_20": "rolling_std(return_1, 20)",
}


def definition_hash(definitions: dict[str, str] | None = None) -> str:
    material = json.dumps(
        definitions if definitions is not None else DEFINITIONS, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(material.encode()).hexdigest()


@dataclass(frozen=True)
class FeatureRow:
    ts: datetime
    values: dict[str, float]


def compute_technical_features(bars: list[Bar]) -> list[FeatureRow]:
    """Compute features per closed bar. Rows still in warm-up (any feature null) are dropped."""
    if not bars:
        return []
    ordered = sorted(bars, key=lambda b: b.ts)
    df = pl.DataFrame(
        {
            "ts": [b.ts for b in ordered],
            "high": [float(b.high) for b in ordered],
            "low": [float(b.low) for b in ordered],
            "close": [float(b.close) for b in ordered],
        }
    )
    df = df.with_columns(
        (pl.col("close") / pl.col("close").shift(1) - 1).alias("return_1"),
        pl.col("close").rolling_mean(window_size=20).alias("sma_20"),
        pl.col("close").ewm_mean(span=20, adjust=False).alias("ema_20"),
        pl.max_horizontal(
            pl.col("high") - pl.col("low"),
            (pl.col("high") - pl.col("close").shift(1)).abs(),
            (pl.col("low") - pl.col("close").shift(1)).abs(),
        )
        .rolling_mean(window_size=14)
        .alias("atr_14"),
    )
    df = df.with_columns(pl.col("return_1").rolling_std(window_size=20).alias("vol_20"))

    cols = list(DEFINITIONS)
    complete = df.drop_nulls(subset=cols)
    rows: list[FeatureRow] = []
    for rec in complete.iter_rows(named=True):
        rows.append(
            FeatureRow(
                ts=rec["ts"],
                values={c: round(float(rec[c]), 8) for c in cols},
            )
        )
    return rows


def write_features(
    engine: Engine,
    *,
    instrument_id: str,
    timeframe: str,
    rows: list[FeatureRow],
    as_of: datetime | None = None,
) -> int:
    """Write technical_v1 rows (see write_feature_rows)."""
    return write_feature_rows(
        engine,
        name=FEATURE_SET_NAME,
        version=FEATURE_SET_VERSION,
        definitions=DEFINITIONS,
        instrument_id=instrument_id,
        timeframe=timeframe,
        rows=rows,
        as_of=as_of,
    )


def write_feature_rows(
    engine: Engine,
    *,
    name: str,
    version: int,
    definitions: dict[str, str],
    instrument_id: str,
    timeframe: str,
    rows: list[FeatureRow],
    as_of: datetime | None = None,
) -> int:
    """Register the feature set if needed and insert feature rows (immutable, insert-only)."""
    if not rows:
        return 0
    as_of_utc = as_of or datetime.now(UTC)
    written = 0
    with engine.begin() as conn:
        set_id = conn.execute(
            text(
                "INSERT INTO feature_store.feature_sets (feature_set_id, name, version, definition_hash) "
                "VALUES (:id, :name, :version, :hash) "
                "ON CONFLICT (name, version) DO UPDATE SET name = EXCLUDED.name "
                "RETURNING feature_set_id"
            ),
            {
                "id": str(uuid4()),
                "name": name,
                "version": version,
                "hash": definition_hash(definitions),
            },
        ).scalar_one()
        for row in rows:
            res = conn.execute(
                text(
                    "INSERT INTO feature_store.feature_values "
                    "(feature_set_id, instrument_id, timeframe, ts, as_of, values) "
                    "VALUES (:set, :i, :tf, :ts, :as_of, CAST(:values AS jsonb)) "
                    "ON CONFLICT (feature_set_id, instrument_id, timeframe, ts) DO NOTHING"
                ),
                {
                    "set": set_id,
                    "i": instrument_id,
                    "tf": timeframe,
                    "ts": row.ts,
                    "as_of": as_of_utc,
                    "values": json.dumps(row.values),
                },
            )
            written += 1 if res.rowcount else 0
    return written


def get_features(
    engine: Engine,
    *,
    instrument_id: str,
    timeframe: str,
    as_of: datetime,
    limit: int | None = None,
    name: str = FEATURE_SET_NAME,
    version: int = FEATURE_SET_VERSION,
) -> list[dict[str, Any]]:
    """Features visible at `as_of` (ts <= as_of and stored as_of <= as_of), oldest first."""
    sql = (
        "SELECT v.ts, v.values FROM feature_store.feature_values v "
        "JOIN feature_store.feature_sets s ON s.feature_set_id = v.feature_set_id "
        "WHERE v.instrument_id = :i AND v.timeframe = :tf AND s.name = :name AND s.version = :version "
        "AND v.ts <= :as_of AND v.as_of <= :as_of ORDER BY v.ts ASC"
    )
    params: dict[str, Any] = {
        "i": instrument_id,
        "tf": timeframe,
        "name": name,
        "version": version,
        "as_of": as_of,
    }
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).all()
    out = [{"ts": r[0], "values": dict(r[1])} for r in rows]
    return out[-limit:] if limit else out

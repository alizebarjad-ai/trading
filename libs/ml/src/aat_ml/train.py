"""Train and register regime (HMM) and direction (LightGBM) models.

  python -m aat_ml train --timeframes 1d

For every symbol/timeframe with enough stored history:
  - fits the Gaussian HMM and stores an inactive candidate `regime_hmm` model
  - fits the calibrated LightGBM, stores an inactive `direction_lgbm` candidate
    and saves its evaluation (Brier, calibration) in `ml.evaluations`
Writes an aggregate Brier report JSON (default `reports/brier_report.json`).
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aat_core.db.session import make_engine
from aat_data.gateway import DataGateway
from sqlalchemy import Engine, text

from aat_ml.direction import train_direction_model
from aat_ml.regime import train_regime_hmm
from aat_ml.registry import save_evaluation, save_model

REGIME_MODEL_NAME = "regime_hmm"
DIRECTION_MODEL_NAME = "direction_lgbm"
DEFAULT_SYMBOLS = "BTC-USD,ETH-USD,EUR-USD,GBP-USD,USD-JPY,XAU-USD"
DEFAULT_INSTRUMENT_VENUES = {
    "BTC-USD": "bybit",
    "ETH-USD": "bybit",
    "EUR-USD": "forexer",
    "GBP-USD": "forexer",
    "USD-JPY": "forexer",
    "XAU-USD": "forexer",
}
DEFAULT_REPORT = "reports/brier_report.json"


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key not in os.environ:
            os.environ[key.strip()] = value.strip()


def _engine() -> Engine:
    _load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    return make_engine(url)


def instrument_id_for(engine: Engine, symbol: str, *, venue: str | None = None) -> str | None:
    """Resolve one canonical instrument; never choose an arbitrary venue match."""
    query = "SELECT instrument_id, venue FROM market_data.instruments WHERE upper(symbol) = upper(:s)"
    params: dict[str, str] = {"s": symbol}
    if venue is not None:
        query += " AND lower(venue) = lower(:v)"
        params["v"] = venue
    query += " ORDER BY lower(venue), instrument_id"
    with engine.connect() as conn:
        rows = conn.execute(text(query), params).mappings().all()
    if not rows:
        return None
    if len(rows) != 1:
        venues = sorted({str(row["venue"]) for row in rows})
        raise ValueError(f"ambiguous instrument {symbol!r}: venues={venues}; configure an explicit venue")
    return str(rows[0]["instrument_id"])


def train_symbol(
    engine: Engine,
    symbol: str,
    timeframe: str,
    *,
    now: datetime | None = None,
    venue: str | None = None,
) -> dict[str, Any]:
    """Train inactive model candidates from one explicitly resolved venue."""
    selected_venue = venue or DEFAULT_INSTRUMENT_VENUES.get(symbol.strip().upper())
    instrument_id = instrument_id_for(engine, symbol, venue=selected_venue)
    if instrument_id is None:
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "venue": selected_venue,
            "skipped": "instrument not seeded at configured venue",
        }
    gateway = DataGateway(engine)
    bars = gateway.get_bars(
        instrument_id=instrument_id,
        timeframe=timeframe,
        as_of=now or datetime.now(UTC),
    )
    entry: dict[str, Any] = {
        "symbol": symbol,
        "timeframe": timeframe,
        "venue": selected_venue,
        "bars": len(bars),
    }

    try:
        hmm = train_regime_hmm(bars)
        rec = save_model(
            engine,
            name=REGIME_MODEL_NAME,
            purpose="market_regime",
            model_ref=hmm.model_ref,
            artifact=hmm.model_bytes,
            params=hmm.params,
            instrument_id=instrument_id,
            timeframe=timeframe,
            training_data_start=hmm.training_data_start,
            training_data_end=hmm.training_data_end,
            training_label_end=hmm.training_data_end,
        )
        hmm_metrics = {
            "n_obs": hmm.n_obs,
            "state_to_regime": hmm.params.get("state_to_regime", {}),
        }
        save_evaluation(
            engine,
            model_id=rec.model_id,
            metrics=hmm_metrics,
            report={"params": hmm.params},
            n_train=hmm.n_obs,
            n_calibration=None,
            n_test=None,
        )
        entry["regime_hmm"] = {
            "model_id": rec.model_id,
            "version": rec.version,
            "model_ref": rec.model_ref,
            "n_obs": hmm.n_obs,
            "state_to_regime": hmm.params.get("state_to_regime"),
            "promotion_status": "candidate_pending_walk_forward_and_economic_validation",
        }
    except ValueError as exc:
        entry["regime_hmm"] = {"skipped": str(exc)}

    try:
        lgbm = train_direction_model(bars)
        rec = save_model(
            engine,
            name=DIRECTION_MODEL_NAME,
            purpose="direction",
            model_ref=lgbm.model_ref,
            artifact=lgbm.model_bytes,
            params=lgbm.params,
            instrument_id=instrument_id,
            timeframe=timeframe,
            training_data_start=lgbm.training_data_start,
            training_data_end=lgbm.training_data_end,
            training_label_end=lgbm.training_label_end,
        )
        evaluation_id = save_evaluation(
            engine,
            model_id=rec.model_id,
            metrics=lgbm.metrics,
            report=lgbm.report,
            n_train=lgbm.n_train,
            n_calibration=lgbm.n_calibration,
            n_test=lgbm.n_test,
        )
        entry["direction_lgbm"] = {
            "model_id": rec.model_id,
            "version": rec.version,
            "model_ref": rec.model_ref,
            "evaluation_id": evaluation_id,
            "splits": lgbm.report["splits"],
            "metrics": lgbm.metrics,
            "promotion_status": "candidate_pending_walk_forward_and_economic_validation",
        }
    except ValueError as exc:
        entry["direction_lgbm"] = {"skipped": str(exc)}
    return entry


def train_all(
    engine: Engine,
    *,
    symbols: list[str],
    timeframes: list[str],
    report_path: Path | None = None,
    instrument_venues: dict[str, str] | None = None,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    entries: list[dict[str, Any]] = []
    venue_overrides = {
        key.strip().upper(): value.strip().lower() for key, value in (instrument_venues or {}).items()
    }
    venue_map = {**DEFAULT_INSTRUMENT_VENUES, **venue_overrides}
    for symbol in symbols:
        for timeframe in timeframes:
            entries.append(
                train_symbol(
                    engine,
                    symbol,
                    timeframe,
                    now=now,
                    venue=venue_map.get(symbol.strip().upper()),
                )
            )
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "report": "out-of-sample Brier, calibration and accuracy on the chronological test split",
        "entries": entries,
    }
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aat_ml", description="ML model training")
    sub = parser.add_subparsers(dest="command", required=True)
    train = sub.add_parser("train", help="train and register regime HMM + direction LightGBM")
    train.add_argument("--symbols", default=DEFAULT_SYMBOLS)
    train.add_argument("--timeframes", default="1d")
    train.add_argument("--report", default=DEFAULT_REPORT)
    train.add_argument(
        "--instrument-venues",
        default="{}",
        help='JSON object mapping symbols to explicit venues, e.g. \'{"EUR-USD":"forexer"}\'',
    )
    args = parser.parse_args(argv)

    engine = _engine()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    timeframes = [t.strip() for t in args.timeframes.split(",") if t.strip()]
    report_path = Path(args.report) if args.report else None
    try:
        instrument_venues = json.loads(args.instrument_venues)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"--instrument-venues must be valid JSON: {exc}") from exc
    if not isinstance(instrument_venues, dict) or any(
        not isinstance(k, str) or not isinstance(v, str) or not v.strip()
        for k, v in instrument_venues.items()
    ):
        raise SystemExit("--instrument-venues must be a JSON object of symbol-to-venue strings")
    report = train_all(
        engine,
        symbols=symbols,
        timeframes=timeframes,
        report_path=report_path,
        instrument_venues=instrument_venues,
    )

    failed = False
    for e in report["entries"]:
        parts = [f"{e['symbol']} venue={e.get('venue')} {e['timeframe']} bars={e.get('bars')}"]
        hmm = e.get("regime_hmm", {})
        if "skipped" in hmm:
            parts.append(f"regime_hmm=SKIP({hmm['skipped']})")
        else:
            parts.append(f"regime_hmm=v{hmm['version']} {hmm['model_ref']}")
            if len(hmm.get("state_to_regime", {})) != 5:
                failed = True
        dirm = e.get("direction_lgbm", {})
        if "skipped" in dirm:
            parts.append(f"direction_lgbm=SKIP({dirm['skipped']})")
        else:
            m = dirm["metrics"]
            parts.append(
                f"direction_lgbm=v{dirm['version']} brier_cal={m['brier_calibrated']} "
                f"brier_raw={m['brier_raw']} acc_cal={m['accuracy_calibrated']} "
                f"brier_clim={m['brier_climatology']} bss={m['brier_skill_score']}"
            )
        print("[OK] " + " | ".join(parts), flush=True)
    if report_path is not None:
        print(f"report: {report_path}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

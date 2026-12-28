"""Train and register regime (HMM) and direction (LightGBM) models.

  python -m aat_ml train --timeframes 1d

For every symbol/timeframe with enough stored history:
  - fits the Gaussian HMM, stores it as active `regime_hmm` model
  - fits the calibrated LightGBM, stores it as active `direction_lgbm` model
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
from aat_ml.registry import activate_model, passes_acceptance_gate, save_evaluation, save_model

REGIME_MODEL_NAME = "regime_hmm"
DIRECTION_MODEL_NAME = "direction_lgbm"
DEFAULT_SYMBOLS = "BTC-USD,ETH-USD,EUR-USD,GBP-USD,USD-JPY,AAPL,MSFT,NVDA,SPY,QQQ"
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


def instrument_id_for(engine: Engine, symbol: str) -> str | None:
    with engine.connect() as conn:
        value = conn.execute(
            text("SELECT instrument_id FROM market_data.instruments WHERE symbol = :s LIMIT 1"),
            {"s": symbol},
        ).scalar()
    return str(value) if value is not None else None


def train_symbol(
    engine: Engine, symbol: str, timeframe: str, *, now: datetime | None = None
) -> dict[str, Any]:
    """Train both models for one symbol/timeframe and return a JSON-friendly summary."""
    instrument_id = instrument_id_for(engine, symbol)
    if instrument_id is None:
        return {"symbol": symbol, "timeframe": timeframe, "skipped": "instrument not seeded"}
    gateway = DataGateway(engine)
    bars = gateway.get_bars(instrument_id=instrument_id, timeframe=timeframe, as_of=now or datetime.now(UTC))
    entry: dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, "bars": len(bars)}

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
        if passes_acceptance_gate(hmm_metrics):
            activate_model(engine, model_id=rec.model_id, metrics=hmm_metrics)
        entry["regime_hmm"] = {
            "model_id": rec.model_id,
            "version": rec.version,
            "model_ref": rec.model_ref,
            "n_obs": hmm.n_obs,
            "state_to_regime": hmm.params.get("state_to_regime"),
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
        if passes_acceptance_gate(lgbm.metrics):
            activate_model(engine, model_id=rec.model_id, metrics=lgbm.metrics)
        entry["direction_lgbm"] = {
            "model_id": rec.model_id,
            "version": rec.version,
            "model_ref": rec.model_ref,
            "evaluation_id": evaluation_id,
            "splits": lgbm.report["splits"],
            "metrics": lgbm.metrics,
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
) -> dict[str, Any]:
    now = datetime.now(UTC)
    entries: list[dict[str, Any]] = []
    for symbol in symbols:
        for timeframe in timeframes:
            entries.append(train_symbol(engine, symbol, timeframe, now=now))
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
    args = parser.parse_args(argv)

    engine = _engine()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    timeframes = [t.strip() for t in args.timeframes.split(",") if t.strip()]
    report_path = Path(args.report) if args.report else None
    report = train_all(engine, symbols=symbols, timeframes=timeframes, report_path=report_path)

    failed = False
    for e in report["entries"]:
        parts = [f"{e['symbol']} {e['timeframe']} bars={e.get('bars')}"]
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

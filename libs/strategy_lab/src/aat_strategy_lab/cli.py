"""CLI for the strategy research lab.

  python -m aat_strategy_lab research --symbols AAPL --timeframe 1d --family trend_following --trials 20
  python -m aat_strategy_lab list
  python -m aat_strategy_lab activate-paper --strategy-id <id> --version 1 \
      --portfolio-id <uuid> --activated-by trader --second-approver admin
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from aat_core.db.session import make_engine
from sqlalchemy import Engine

from aat_strategy_lab.market_context_factory import build_market_context
from aat_strategy_lab.research import ResearchConfig, run_research_cycle
from aat_strategy_lab.store import (
    LifecycleError,
    PaperActivationError,
    activate_paper,
    list_strategies,
)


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


def _parse_as_of(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def cmd_research(args: argparse.Namespace) -> int:
    symbols = tuple(s.strip() for s in args.symbols.split(",") if s.strip())
    market_config_payload: dict[str, object] = {}
    if args.market_config:
        try:
            loaded_config = json.loads(Path(args.market_config).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[FAIL] market config: {exc}", file=sys.stderr)
            return 1
        if not isinstance(loaded_config, dict):
            print("[FAIL] market config root must be a JSON object", file=sys.stderr)
            return 1
        market_config_payload = loaded_config
    raw_data_venues = market_config_payload.get("data_venues", {})
    if not isinstance(raw_data_venues, dict) or any(
        not isinstance(symbol, str)
        or not isinstance(venue, str)
        or not symbol.strip()
        or not venue.strip()
        for symbol, venue in raw_data_venues.items()
    ):
        print("[FAIL] data_venues must map symbols to non-empty venue names", file=sys.stderr)
        return 1
    config = ResearchConfig(
        symbols=symbols,
        timeframe=args.timeframe,
        as_of=_parse_as_of(args.as_of),
        family=args.family,
        trials=args.trials,
        walk_forward_folds=args.walk_forward_folds,
        seed=args.seed,
        root=Path(args.root),
        reports_root=Path(args.reports_root),
        persist=not args.no_persist,
        use_llm=not args.no_llm,
        data_venues=(
            {str(symbol): str(venue) for symbol, venue in raw_data_venues.items()} or None
        ),
    )
    engine = _engine()
    try:
        if args.market_config:
            config = replace(
                config,
                market_context=build_market_context(
                    engine,
                    symbols=symbols,
                    timeframe=args.timeframe,
                    as_of=config.as_of,
                    config=Path(args.market_config),
                ),
            )
        summary = run_research_cycle(engine, config)
    except Exception as exc:
        print(f"[FAIL] research: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    engine = _engine()
    rows = list_strategies(engine)
    print(json.dumps([{k: str(v) for k, v in row.items()} for row in rows], ensure_ascii=False))
    return 0


def cmd_activate_paper(args: argparse.Namespace) -> int:
    engine = _engine()
    try:
        deployment_id = activate_paper(
            engine,
            strategy_id=args.strategy_id,
            version=args.version,
            portfolio_id=args.portfolio_id,
            activated_by=args.activated_by,
            second_approver=args.second_approver,
            capital_alloc=args.capital_alloc,
        )
    except (PaperActivationError, LifecycleError) as exc:
        print(f"[DENIED] {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"deployment_id": deployment_id, "mode": "paper", "status": "active"}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aat_strategy_lab", description="Strategy research lab")
    sub = parser.add_subparsers(dest="command", required=True)

    research = sub.add_parser("research", help="run one autonomous strategy research cycle")
    research.add_argument("--symbols", default="AAPL")
    research.add_argument("--timeframe", default="1d")
    research.add_argument("--as-of", default=None)
    research.add_argument("--family", default=None)
    research.add_argument("--trials", type=int, default=15)
    research.add_argument("--walk-forward-folds", type=int, default=3)
    research.add_argument("--seed", type=int, default=42)
    research.add_argument("--root", default="strategies")
    research.add_argument("--reports-root", default="reports/strategy_runs")
    research.add_argument(
        "--market-config",
        default=None,
        help="JSON file with broker instrument_venues, historical data_venues, FX allowlist and explicit costs",
    )
    research.add_argument(
        "--no-llm", action="store_true", help="skip the LLM Gateway and use the deterministic hypothesis"
    )
    research.add_argument(
        "--no-persist",
        action="store_true",
        help="run research without writing strategies, backtests, or validations to the database",
    )
    research.set_defaults(func=cmd_research)

    lst = sub.add_parser("list", help="list strategies and versions")
    lst.set_defaults(func=cmd_list)

    act = sub.add_parser("activate-paper", help="activate a validated strategy in paper mode")
    act.add_argument("--strategy-id", required=True)
    act.add_argument("--version", type=int, default=1)
    act.add_argument("--portfolio-id", required=True)
    act.add_argument("--activated-by", required=True)
    act.add_argument("--second-approver", required=True)
    act.add_argument("--capital-alloc", type=float, default=None)
    act.set_defaults(func=cmd_activate_paper)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

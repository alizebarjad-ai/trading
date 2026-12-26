"""CLI for the audit chain verification job.

  python -m aat_core.audit verify
  python -m aat_core.audit verify --full

Reads DATABASE_URL from the environment (or .env in the working directory).
Exit code 0 = chain valid, 1 = chain broken (raises a P1 alert in ops).
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path

from aat_core.audit.verify import verify_chain_in_db
from aat_core.db.session import make_engine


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


def cmd_verify(args: argparse.Namespace) -> int:
    _load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    engine = make_engine(url)
    try:
        result = verify_chain_in_db(engine, full=bool(args.full))
    finally:
        engine.dispose()
    out = asdict(result)
    out["verified_at"] = result.verified_at.isoformat()
    print(json.dumps(out, ensure_ascii=False), flush=True)
    return 0 if result.ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aat_core.audit", description="Audit chain verification job")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("verify", help="verify the audit hash chain and store a checkpoint")
    run.add_argument(
        "--full", action="store_true", help="re-verify the whole chain from genesis, not from checkpoint"
    )
    run.set_defaults(func=cmd_verify)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

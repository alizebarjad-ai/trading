"""Regression tests for migration SQL that guards irreversible downgrades."""

from pathlib import Path


def test_taker_flow_downgrade_guard_closes_postgres_dollar_quote() -> None:
    migration = (
        Path(__file__).resolve().parents[2]
        / "infra/migrations/versions/0033_taker_flow_kind.py"
    ).read_text(encoding="utf-8")
    downgrade = migration.split("def downgrade()", maxsplit=1)[1]
    guard = downgrade.split('"""', maxsplit=2)[1]

    assert guard.lstrip().startswith("DO $aat$")
    assert guard.rstrip().endswith("END; $aat$;")

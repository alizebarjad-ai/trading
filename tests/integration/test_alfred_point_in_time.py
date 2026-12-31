"""Integration tests: ALFRED vintage sync into market_data.releases (point-in-time).

Needs a real PostgreSQL: AAT_TEST_DATABASE_URL.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from aat_core.db.session import make_engine
from aat_data.gateway import DataGateway
from aat_fred.sync import sync_series
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

TEST_DB_URL = os.environ.get("AAT_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="AAT_TEST_DATABASE_URL is not set"),
]

AS_OF = datetime(2024, 3, 25, 12, 0, 0, tzinfo=UTC)


def _alfred_get(url: str, params: dict) -> tuple[int, str]:
    # Two observations: one published early, one published late.
    body = json.dumps(
        {
            "observations": [
                {"date": "2024-01-01", "value": "4.5", "realtime_start": "2024-01-03"},
                {"date": "2024-02-01", "value": "4.6", "realtime_start": "2024-03-20"},
            ]
        }
    )
    return 200, body


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert TEST_DB_URL is not None
    os.environ["AAT_MIGRATION_DATABASE_URL"] = TEST_DB_URL
    command.upgrade(Config("infra/migrations/alembic.ini"), "head")
    eng = make_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM market_data.releases WHERE kind = 'fred_series'"))
    yield eng
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM market_data.releases WHERE kind = 'fred_series'"))
    eng.dispose()


def test_alfred_sync_uses_vintage_publication_dates(engine: Engine) -> None:
    res = sync_series(engine, "FEDFUNDS", get=_alfred_get, now=AS_OF, api_key="dummy")
    assert res.inserted == 2
    assert res.observations == 2

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT published_at, payload->>'vintage_date' AS v, payload->>'publication_source' AS src "
                "FROM market_data.releases WHERE kind = 'fred_series'"
            )
        ).all()
    assert len(rows) == 2
    published_by_vintage = {str(row[1]): row[0] for row in rows}
    assert published_by_vintage["2024-01-03"] == datetime(2024, 1, 4, tzinfo=UTC)
    assert published_by_vintage["2024-03-20"] == datetime(2024, 3, 21, tzinfo=UTC)
    assert all(row[2] == "alfred" for row in rows)


def test_alfred_sync_idempotent(engine: Engine) -> None:
    first = sync_series(engine, "FEDFUNDS", get=_alfred_get, now=AS_OF, api_key="dummy")
    # already inserted
    assert first.inserted == 0


def test_alfred_point_in_time_visibility(engine: Engine) -> None:
    from aat_data.gateway import DataGateway

    with engine.begin() as conn:
        conn.execute(
            text("UPDATE market_data.releases SET received_at = published_at WHERE kind = 'fred_series'")
        )
    gw = DataGateway(engine)
    # before early vintage publication: nothing visible
    early = gw.get_releases(kind="fred_series", as_of=datetime(2024, 1, 2, tzinfo=UTC), instrument_id=None)
    assert len(early) == 0
    # A date-only ALFRED vintage is not intraday-visible on its vintage date.
    same_day = gw.get_releases(
        kind="fred_series", as_of=datetime(2024, 1, 3, 23, 59, tzinfo=UTC), instrument_id=None
    )
    assert len(same_day) == 0
    # Visible only from the next UTC day boundary.
    mid = gw.get_releases(kind="fred_series", as_of=datetime(2024, 1, 4, tzinfo=UTC), instrument_id=None)
    assert len(mid) == 1
    # late vintage still not visible until its publication date
    late = gw.get_releases(kind="fred_series", as_of=datetime(2024, 3, 19, tzinfo=UTC), instrument_id=None)
    assert len(late) == 1
    after_late = gw.get_releases(
        kind="fred_series", as_of=datetime(2024, 3, 21, tzinfo=UTC), instrument_id=None
    )
    assert len(after_late) == 2


def test_legacy_alfred_rows_are_guarded_from_same_day_lookahead(engine: Engine) -> None:
    """Old rows stored at vintage-date midnight remain hidden until next UTC day."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.releases "
                "(release_id, instrument_id, kind, published_at, received_at, source, source_url, "
                "payload, content_hash) "
                "VALUES (:id, NULL, 'fred_series', :published, :received, 'fred', :url, "
                "CAST(:payload AS jsonb), :hash)"
            ),
            {
                "id": str(uuid4()),
                "published": datetime(2024, 3, 22, tzinfo=UTC),
                "received": datetime(2024, 3, 22, tzinfo=UTC),
                "url": "https://api.stlouisfed.org/fred/series/observations",
                "payload": json.dumps(
                    {
                        "series_id": "FEDFUNDS",
                        "vintage_date": "2024-03-22",
                        "publication_source": "alfred",
                        "usable_for_point_in_time": True,
                    }
                ),
                "hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            },
        )
    gw = DataGateway(engine)
    same_day = gw.get_releases(
        kind="fred_series", as_of=datetime(2024, 3, 22, 23, 59, tzinfo=UTC), instrument_id=None
    )
    assert len(same_day) == 2
    next_day = gw.get_releases(
        kind="fred_series", as_of=datetime(2024, 3, 23, tzinfo=UTC), instrument_id=None
    )
    assert len(next_day) == 3


def test_estimated_fred_release_is_excluded_from_point_in_time_reads(engine: Engine) -> None:
    """An estimated release lag must never masquerade as an actual publication time."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO market_data.releases "
                "(release_id, instrument_id, kind, published_at, received_at, source, source_url, "
                "payload, content_hash) "
                "VALUES (:id, NULL, 'fred_series', :published, :received, 'fred', :url, "
                "CAST(:payload AS jsonb), :hash)"
            ),
            {
                "id": str(uuid4()),
                "published": datetime(2023, 2, 15, tzinfo=UTC),
                "received": datetime(2023, 2, 15, tzinfo=UTC),
                "url": "https://fred.stlouisfed.org/",
                "payload": json.dumps(
                    {
                        "series_id": "FEDFUNDS",
                        "publication_source": "estimated",
                        "vintage_estimated": True,
                        "usable_for_point_in_time": False,
                    }
                ),
                "hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            },
        )
    gw = DataGateway(engine)
    visible = gw.get_releases(
        kind="fred_series",
        as_of=datetime(2023, 3, 1, tzinfo=UTC),
        instrument_id=None,
    )
    assert visible == []

"""Phase 2: news tables, event impact stats and LLM usage log (docs/02 §5, docs/04 §6).

Revision ID: 0008_news_llm
Revises: 0007_audit_verifications
"""

from __future__ import annotations

from alembic import op

revision = "0008_news_llm"
down_revision = "0007_audit_verifications"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE intel.news_items (
      news_id          UUID PRIMARY KEY,
      source           TEXT NOT NULL,
      source_url       TEXT,
      title            TEXT NOT NULL,
      body             TEXT,
      published_at     TIMESTAMPTZ NOT NULL,
      received_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
      content_hash     TEXT NOT NULL UNIQUE,
      language         TEXT,
      trust_score      NUMERIC(4,3) NOT NULL CHECK (trust_score BETWEEN 0 AND 1)
    )
    """,
    "CREATE INDEX ix_news_items_published ON intel.news_items (published_at DESC)",
    "CREATE INDEX ix_news_items_source ON intel.news_items (source)",
    """
    CREATE TABLE intel.news_analysis (
      news_id          UUID PRIMARY KEY REFERENCES intel.news_items,
      importance       NUMERIC(4,3) NOT NULL CHECK (importance BETWEEN 0 AND 1),
      instruments      TEXT[] NOT NULL,
      topics           TEXT[] NOT NULL,
      event_class      TEXT NOT NULL DEFAULT 'general',
      sentiment        NUMERIC(5,4) NOT NULL CHECK (sentiment BETWEEN -1 AND 1),
      impact_horizon   TEXT NOT NULL,
      contradictions   UUID[] NOT NULL DEFAULT '{}',
      model_ref        TEXT NOT NULL,
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_news_analysis_instruments ON intel.news_analysis USING GIN (instruments)",
    """
    CREATE TABLE intel.event_impact_stats (
      event_class      TEXT NOT NULL,
      instrument_id    UUID NOT NULL REFERENCES market_data.instruments,
      horizon          TEXT NOT NULL,
      sample_size      INTEGER NOT NULL CHECK (sample_size > 0),
      mean_return      NUMERIC(10,6) NOT NULL,
      stdev_return     NUMERIC(10,6) NOT NULL,
      hit_rate         NUMERIC(4,3) NOT NULL CHECK (hit_rate BETWEEN 0 AND 1),
      computed_at      TIMESTAMPTZ NOT NULL,
      PRIMARY KEY (event_class, instrument_id, horizon)
    )
    """,
    """
    CREATE TABLE ops.llm_usage (
      usage_id         BIGSERIAL PRIMARY KEY,
      occurred_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
      provider         TEXT NOT NULL,
      model            TEXT NOT NULL,
      agent            TEXT NOT NULL,
      prompt_tokens    INTEGER NOT NULL DEFAULT 0,
      completion_tokens INTEGER NOT NULL DEFAULT 0,
      cost_usd         NUMERIC(12,6) NOT NULL DEFAULT 0,
      latency_ms       INTEGER,
      ok               BOOLEAN NOT NULL,
      error            TEXT
    )
    """,
    "CREATE INDEX ix_llm_usage_occurred ON ops.llm_usage (occurred_at DESC)",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ops.llm_usage")
    op.execute("DROP TABLE IF EXISTS intel.event_impact_stats")
    op.execute("DROP TABLE IF EXISTS intel.news_analysis")
    op.execute("DROP TABLE IF EXISTS intel.news_items")

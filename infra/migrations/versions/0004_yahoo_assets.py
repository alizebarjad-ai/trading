"""Phase 1: seed forex (EUR-USD, GBP-USD, USD-JPY) and US equities/ETFs (Yahoo Finance venue).

Revision ID: 0004_yahoo_assets
Revises: 0003_feature_tf
"""

from __future__ import annotations

from alembic import op

revision = "0004_yahoo_assets"
down_revision = "0003_feature_tf"
branch_labels = None
depends_on = None

INSTRUMENTS: list[tuple[str, str, str, str, str, str, str, str, str, str, str]] = [
    # (instrument_id, symbol, asset_class, base_ccy, quote_ccy, contract_size, tick_size, lot_step, min_notional, venue_symbol)
    ("0194a0b1-0000-7000-8000-000000000101", "EUR-USD", "forex", "EUR", "USD", "100000", "0.0001", "0.01", "1000", "EURUSD=X"),
    ("0194a0b1-0000-7000-8000-000000000102", "GBP-USD", "forex", "GBP", "USD", "100000", "0.0001", "0.01", "1000", "GBPUSD=X"),
    ("0194a0b1-0000-7000-8000-000000000103", "USD-JPY", "forex", "USD", "JPY", "100000", "0.01", "0.01", "1000", "USDJPY=X"),
    ("0194a0b1-0000-7000-8000-000000000201", "AAPL", "equity", "AAPL", "USD", "1", "0.01", "0.01", "1", "AAPL"),
    ("0194a0b1-0000-7000-8000-000000000202", "MSFT", "equity", "MSFT", "USD", "1", "0.01", "0.01", "1", "MSFT"),
    ("0194a0b1-0000-7000-8000-000000000203", "NVDA", "equity", "NVDA", "USD", "1", "0.01", "0.01", "1", "NVDA"),
    ("0194a0b1-0000-7000-8000-000000000204", "SPY", "etf", "SPY", "USD", "1", "0.01", "0.01", "1", "SPY"),
    ("0194a0b1-0000-7000-8000-000000000205", "QQQ", "etf", "QQQ", "USD", "1", "0.01", "0.01", "1", "QQQ"),
]


def upgrade() -> None:
    for (
        instrument_id,
        symbol,
        asset_class,
        base_ccy,
        quote_ccy,
        contract_size,
        tick_size,
        lot_step,
        min_notional,
        venue_symbol,
    ) in INSTRUMENTS:
        op.execute(
            f"""
            INSERT INTO market_data.instruments
              (instrument_id, symbol, asset_class, venue, base_ccy, quote_ccy,
               contract_size, tick_size, lot_step, min_notional, tradable, venue_symbol)
            VALUES
              ('{instrument_id}', '{symbol}', '{asset_class}', 'yahoo', '{base_ccy}', '{quote_ccy}',
               {contract_size}, {tick_size}, {lot_step}, {min_notional}, TRUE, '{venue_symbol}')
            ON CONFLICT (instrument_id) DO NOTHING
            """
        )


def downgrade() -> None:
    ids = ", ".join(f"'{row[0]}'" for row in INSTRUMENTS)
    op.execute(f"DELETE FROM market_data.instruments WHERE instrument_id IN ({ids})")

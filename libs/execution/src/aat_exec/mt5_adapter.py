"""MetaTrader 5 broker adapter (preparation only, no real orders).

This adapter implements the read-side of :class:`BrokerAdapter` so that AAT can
inspect an MT5 terminal (account, symbols, prices, positions, history) for
paper/demo workflows. Order submission is deliberately disabled: ``submit`` and
``cancel`` raise :class:`MT5TradingDisabled` until an explicit, separate owner
approval enables live/demo order flow.

The official ``MetaTrader5`` Python package is imported lazily and only on
Windows; importing this module must never fail on other platforms.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from aat_exec.adapter import (
    VenueAck,
    VenueOrderView,
    VenuePositionView,
)


class MT5TradingDisabled(RuntimeError):
    """Raised when an order operation is attempted before explicit approval."""


class MT5Unavailable(RuntimeError):
    """Raised when the MetaTrader5 terminal/package cannot be reached."""


@dataclass
class MT5AccountInfo:
    login: int
    server: str
    currency: str
    balance: float
    equity: float
    margin: float
    free_margin: float
    leverage: int


def _load_mt5() -> Any:
    try:
        import MetaTrader5 as mt5  # type: ignore[import-not-found]
    except Exception as exc:  # pragma: no cover - platform dependent
        raise MT5Unavailable("MetaTrader5 package is not available") from exc
    return mt5


class MT5BrokerAdapter:
    """Read-only MT5 adapter. Never submits real orders."""

    venue: str = "mt5"

    def __init__(
        self,
        *,
        terminal_path: str | None = None,
        login: int | None = None,
        password: str | None = None,
        server: str | None = None,
    ) -> None:
        self._terminal_path = terminal_path
        self._login = login
        self._password = password
        self._server = server
        self._mt5_module: Any = None

    def _mt5(self) -> Any:
        if self._mt5_module is None:
            mt5 = _load_mt5()
            ok = mt5.initialize(path=self._terminal_path) if self._terminal_path else mt5.initialize()
            if not ok:
                raise MT5Unavailable(f"MT5 initialize failed: {mt5.last_error()}")
            if self._login is not None and not mt5.login(
                self._login, password=self._password, server=self._server
            ):
                raise MT5Unavailable(f"MT5 login failed: {mt5.last_error()}")
            self._mt5_module = mt5
        return self._mt5_module

    def connected(self) -> bool:
        try:
            mt5 = self._mt5()
            return bool(mt5.terminal_info() is not None)
        except Exception:
            return False

    def account_info(self) -> MT5AccountInfo:
        mt5 = self._mt5()
        info = mt5.account_info()
        if info is None:
            raise MT5Unavailable(f"MT5 account_info failed: {mt5.last_error()}")
        return MT5AccountInfo(
            login=int(info.login),
            server=str(info.server),
            currency=str(info.currency),
            balance=float(info.balance),
            equity=float(info.equity),
            margin=float(info.margin),
            free_margin=float(info.margin_free),
            leverage=int(info.leverage),
        )

    def symbol_info(self, symbol: str) -> dict[str, Any]:
        mt5 = self._mt5()
        info = mt5.symbol_info(symbol)
        if info is None:
            raise MT5Unavailable(f"MT5 symbol_info failed for {symbol}: {mt5.last_error()}")
        return {
            "symbol": str(info.name),
            "digits": int(info.digits),
            "point": float(info.point),
            "trade_contract_size": float(info.trade_contract_size),
            "volume_min": float(info.volume_min),
            "volume_max": float(info.volume_max),
            "volume_step": float(info.volume_step),
            "bid": float(info.bid),
            "ask": float(info.ask),
            "spread": int(info.spread),
            "margin_initial": float(info.margin_initial),
            "margin_maintenance": float(info.margin_maintenance),
        }

    def positions(self, account_ref: str) -> tuple[VenuePositionView, ...]:
        mt5 = self._mt5()
        positions = mt5.positions_get() or []
        out: list[VenuePositionView] = []
        for p in positions:
            side = "long" if int(p.type) == 0 else "short"
            out.append(
                VenuePositionView(
                    symbol=str(p.symbol),
                    side=side,
                    quantity=Decimal(str(p.volume)),
                    avg_entry_price=Decimal(str(p.price_open)),
                )
            )
        return tuple(out)

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]:
        mt5 = self._mt5()
        orders = mt5.orders_get() or []
        out: list[VenueOrderView] = []
        for o in orders:
            out.append(
                VenueOrderView(
                    client_order_id=str(o.ticket),
                    venue_order_id=str(o.ticket),
                    state="ACKNOWLEDGED",
                    quantity=Decimal(str(o.volume_current)),
                    filled_quantity=Decimal("0"),
                    symbol=str(o.symbol),
                    order_type="market",
                    reduce_only=False,
                    avg_filled_price=None,
                )
            )
        return tuple(out)

    def submit(self, request: Any, *, now: datetime) -> VenueAck:
        raise MT5TradingDisabled("MT5 order submission is disabled; requires explicit owner approval")

    def cancel(self, client_order_id: str, *, now: datetime, venue_order_id: str | None = None) -> bool:
        raise MT5TradingDisabled("MT5 order cancellation is disabled; requires explicit owner approval")

    def shutdown(self) -> None:
        if self._mt5_module is not None:
            import contextlib

            with contextlib.suppress(Exception):
                self._mt5_module.shutdown()
            self._mt5_module = None


__all__ = ["MT5AccountInfo", "MT5BrokerAdapter", "MT5TradingDisabled", "MT5Unavailable"]

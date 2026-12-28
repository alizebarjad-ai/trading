"""Signal Coordinator: single path from strategy signals to signed paper orders.

The coordinator is the only component allowed to turn a strategy signal into a
``TradeIntent``. It never approves risk itself and never submits an order
without a valid signed ``RiskDecision``. Risk evaluation and order submission
are injected as callables so the module stays deterministic and testable.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.config.constants import IntentType, Mode, OrderSide
from aat_core.contracts.risk import RiskDecision, TradeIntent

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Signal:
    """A single strategy signal produced by a strategy engine."""

    signal_id: str
    strategy_id: UUID
    strategy_version: int
    symbol: str
    asset_class: str
    market: str
    side: OrderSide
    signal_ts: datetime
    data_ts: datetime
    reference_price: Decimal
    intent_type: IntentType = IntentType.ENTRY
    stop_price: Decimal | None = None
    take_profit_price: Decimal | None = None
    quantity_hint: Decimal | None = None
    confidence: float = 0.0
    horizon_bars: int = 1
    reason: str = ""
    model_ref: str | None = None
    model_version: int | None = None
    expires_after_s: int = 300
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CoordinatorResult:
    status: (
        str  # approved | rejected | deduped | expired | stale_data | conflict | invalid | submitted | failed
    )
    signal_id: str
    trade_intent: TradeIntent | None = None
    risk_decision: RiskDecision | None = None
    order_result: dict[str, Any] | None = None
    reason: str = ""


class SignalCoordinator:
    """Coordinates signals into paper orders behind the Risk Kernel."""

    def __init__(
        self,
        *,
        portfolio_id: UUID,
        account_id: UUID,
        mode: Mode = Mode.PAPER,
        environment: str = "dev",
        max_data_age_s: int = 120,
        risk_evaluator: Callable[[TradeIntent], RiskDecision | None] | None = None,
        order_submitter: Callable[[TradeIntent, RiskDecision], dict[str, Any]] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        audit: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.portfolio_id = portfolio_id
        self.account_id = account_id
        self.mode = mode
        self.environment = environment
        self.max_data_age_s = max_data_age_s
        self.risk_evaluator = risk_evaluator
        self.order_submitter = order_submitter
        self._now = now_fn or (lambda: datetime.now(UTC))
        self._audit = audit or (lambda _a, _p: None)
        self._seen_signals: set[str] = set()
        self._open_opportunities: dict[str, Signal] = {}
        self._results: list[CoordinatorResult] = []

    def _now_utc(self) -> datetime:
        n = self._now()
        if n.tzinfo is None:
            return n.replace(tzinfo=UTC)
        return n.astimezone(UTC)

    def _opportunity_key(self, signal: Signal) -> str:
        return f"{signal.symbol}|{signal.side.value}|{signal.intent_type.value}|{signal.strategy_id}"

    def _is_expired(self, signal: Signal, now: datetime) -> bool:
        expiry = signal.signal_ts + timedelta(seconds=signal.expires_after_s)
        return now > expiry

    def _is_stale_data(self, signal: Signal, now: datetime) -> bool:
        age = (now - signal.data_ts).total_seconds()
        return age > self.max_data_age_s

    def _validate(self, signal: Signal) -> str | None:
        if signal.reference_price is None or signal.reference_price <= 0:
            return "invalid reference price"
        if signal.intent_type is IntentType.ENTRY and signal.stop_price is None:
            return "entry requires stop price"
        if signal.strategy_version < 1:
            return "invalid strategy version"
        return None

    def _dedup(self, signal: Signal) -> bool:
        if signal.signal_id in self._seen_signals:
            return True
        key = self._opportunity_key(signal)
        existing = self._open_opportunities.get(key)
        return existing is not None and existing.signal_id != signal.signal_id

    def _conflict(self, signal: Signal) -> bool:
        # Opposing side for the same symbol/strategy family already open.
        for _key, existing in self._open_opportunities.items():
            if (
                existing.symbol == signal.symbol
                and existing.side != signal.side
                and existing.intent_type is IntentType.ENTRY
                and signal.intent_type is IntentType.ENTRY
            ):
                return True
        return False

    def process(self, signal: Signal) -> CoordinatorResult:
        now = self._now_utc()
        # Validate
        verr = self._validate(signal)
        if verr is not None:
            res = CoordinatorResult(status="invalid", signal_id=signal.signal_id, reason=verr)
            self._results.append(res)
            self._audit("signal.rejected", {"signal_id": signal.signal_id, "reason": verr})
            return res

        # Expiry
        if self._is_expired(signal, now):
            res = CoordinatorResult(status="expired", signal_id=signal.signal_id, reason="signal expired")
            self._results.append(res)
            self._audit("signal.expired", {"signal_id": signal.signal_id})
            return res

        # Stale data
        if self._is_stale_data(signal, now):
            res = CoordinatorResult(
                status="stale_data", signal_id=signal.signal_id, reason="stale market data"
            )
            self._results.append(res)
            self._audit("signal.stale_data", {"signal_id": signal.signal_id})
            return res

        # Dedup
        if self._dedup(signal):
            res = CoordinatorResult(status="deduped", signal_id=signal.signal_id, reason="duplicate signal")
            self._results.append(res)
            self._audit("signal.deduped", {"signal_id": signal.signal_id})
            return res

        # Conflict
        if self._conflict(signal):
            res = CoordinatorResult(
                status="conflict", signal_id=signal.signal_id, reason="conflicting open signal"
            )
            self._results.append(res)
            self._audit("signal.conflict", {"signal_id": signal.signal_id})
            return res

        # Build TradeIntent
        signal_bar_ts = signal.signal_ts
        if signal_bar_ts.tzinfo is None:
            signal_bar_ts = signal_bar_ts.replace(tzinfo=UTC)
        as_of = signal.data_ts
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=UTC)

        try:
            intent = TradeIntent(
                portfolio_id=self.portfolio_id,
                account_id=self.account_id,
                mode=self.mode,
                strategy_id=signal.strategy_id,
                strategy_version=signal.strategy_version,
                instrument_id=self._instrument_uuid(signal.symbol),
                side=signal.side,
                intent_type=signal.intent_type,
                signal_bar_ts=signal_bar_ts,
                entry_ref_price=signal.reference_price,
                stop_price=signal.stop_price,
                take_profit_price=signal.take_profit_price,
                requested_quantity=signal.quantity_hint,
                signal={
                    "signal_id": signal.signal_id,
                    "confidence": signal.confidence,
                    "reason": signal.reason,
                    "model_ref": signal.model_ref,
                },
                as_of=as_of,
            )
        except Exception as exc:
            res = CoordinatorResult(
                status="invalid", signal_id=signal.signal_id, reason=f"intent build failed: {exc}"
            )
            self._results.append(res)
            return res

        # Risk evaluation
        if self.risk_evaluator is None:
            res = CoordinatorResult(
                status="failed", signal_id=signal.signal_id, trade_intent=intent, reason="no risk evaluator"
            )
            self._results.append(res)
            return res
        decision = self.risk_evaluator(intent)
        if decision is None or decision.verdict.value == "reject":
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="risk kernel rejected" if decision is not None else "no risk decision",
            )
            self._results.append(res)
            self._audit("signal.risk_rejected", {"signal_id": signal.signal_id})
            return res

        # Mark seen only after passing risk
        self._seen_signals.add(signal.signal_id)
        self._open_opportunities[self._opportunity_key(signal)] = signal

        # Submit paper order
        if self.order_submitter is None:
            res = CoordinatorResult(
                status="approved",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="approved (no submitter)",
            )
            self._results.append(res)
            return res
        try:
            order_result = self.order_submitter(intent, decision)
        except Exception as exc:
            res = CoordinatorResult(
                status="failed",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason=f"submission failed: {exc}",
            )
            self._results.append(res)
            self._audit("signal.submission_failed", {"signal_id": signal.signal_id, "error": str(exc)})
            return res

        res = CoordinatorResult(
            status="submitted",
            signal_id=signal.signal_id,
            trade_intent=intent,
            risk_decision=decision,
            order_result=order_result,
            reason="paper order submitted",
        )
        self._results.append(res)
        self._audit("signal.submitted", {"signal_id": signal.signal_id, "order": order_result})
        return res

    def _instrument_uuid(self, symbol: str) -> UUID:
        # Deterministic UUID derived from symbol so the same symbol always maps
        # to the same instrument id within a coordinator instance's tests.
        h = hashlib.sha256(symbol.encode("utf-8")).hexdigest()
        return UUID(f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}")

    def close_opportunity(self, signal: Signal) -> None:
        self._open_opportunities.pop(self._opportunity_key(signal), None)

    @property
    def results(self) -> list[CoordinatorResult]:
        return list(self._results)

    def reset(self) -> None:
        self._seen_signals.clear()
        self._open_opportunities.clear()
        self._results.clear()

"""Signal Coordinator: single path from strategy signals to signed paper orders.

The coordinator is the only component allowed to turn a strategy signal into a
``TradeIntent``. It never approves risk itself and never submits an order
without a valid signed ``RiskDecision``. Risk evaluation and order submission
are injected as callables so the module stays deterministic and testable.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from aat_core.config.constants import IntentType, Mode, OrderSide
from aat_core.contracts.risk import OrderSpec, RiskDecision, TradeIntent, trade_intent_hash
from aat_core.contracts.signing import verify_decision
from aat_core.symbols import normalize_symbol

logger = logging.getLogger(__name__)

ALLOWED_VERDICTS = frozenset({"approve", "resize"})
MAX_FUTURE_SKEW_S = 5
MAX_DATA_AGE_DEFAULT_S = 120


@dataclass(frozen=True)
class InstrumentRef:
    """Resolved instrument metadata from the registry/database."""

    instrument_id: UUID
    symbol: str  # canonical
    venue: str
    asset_class: str
    market: str
    tradable: bool = True


@dataclass(frozen=True)
class Signal:
    """A single strategy signal produced by a strategy engine."""

    signal_id: str
    strategy_id: UUID
    strategy_version: int
    symbol: str
    instrument_id: UUID
    venue: str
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
    source_ref: str | None = None
    data_snapshot_hash: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CoordinatorResult:
    status: str
    signal_id: str
    trade_intent: TradeIntent | None = None
    risk_decision: RiskDecision | None = None
    order_result: dict[str, Any] | None = None
    reason: str = ""


class SignalCoordinator:
    def __init__(
        self,
        *,
        portfolio_id: UUID,
        account_id: UUID,
        mode: Mode = Mode.PAPER,
        environment: str = "dev",
        max_data_age_s: int = MAX_DATA_AGE_DEFAULT_S,
        instrument_resolver: Callable[[UUID], InstrumentRef | None] | None = None,
        risk_evaluator: Callable[[TradeIntent], RiskDecision | None] | None = None,
        order_submitter: Callable[[TradeIntent, RiskDecision], dict[str, Any]] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        audit: Callable[[str, dict[str, Any]], None] | None = None,
        idempotency_claim: Callable[[str], bool] | None = None,
        idempotency_release: Callable[[str], None] | None = None,
        signing_key: bytes | None = None,
        max_decision_age_s: int = 30,
        live_allowed: bool = False,
    ) -> None:
        self.portfolio_id = portfolio_id
        self.account_id = account_id
        self.mode = mode
        self.environment = environment
        self.max_data_age_s = max_data_age_s
        self.instrument_resolver = instrument_resolver
        self.risk_evaluator = risk_evaluator
        self.order_submitter = order_submitter
        self._now = now_fn or (lambda: datetime.now(UTC))
        self._audit = audit or (lambda _a, _p: None)
        # Fail-closed: without a persistent idempotency claim, never allow submit.
        self._claim = idempotency_claim if idempotency_claim is not None else (lambda _k: False)
        self._release = idempotency_release if idempotency_release is not None else (lambda _k: None)
        self.signing_key = signing_key
        self.max_decision_age_s = max_decision_age_s
        self.live_allowed = live_allowed
        self._lock = threading.Lock()
        self._results: list[CoordinatorResult] = []

    def _now_utc(self) -> datetime:
        n = self._now()
        if n.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        return n.astimezone(UTC)

    def _to_utc(self, value: datetime, field: str) -> datetime | None:
        if value.tzinfo is None:
            return None
        return value.astimezone(UTC)

    def _audit_event(self, action: str, payload: dict[str, Any]) -> None:
        try:
            self._audit(action, payload)
        except Exception:
            logger.exception("audit failed for %s", action)

    def _validate(
        self, signal: Signal, now: datetime
    ) -> tuple[str | None, str | None, InstrumentRef | None, str | None]:
        # Returns (error_reason, normalized_symbol, instrument_ref, normalized_symbol_str)
        # 1. normalize symbol
        try:
            canonical = normalize_symbol(signal.symbol)
        except ValueError as exc:
            return (f"invalid symbol: {exc}", None, None, None)
        if not isinstance(signal.instrument_id, UUID):
            return ("invalid instrument_id", canonical, None, canonical)
        if not isinstance(signal.venue, str) or not signal.venue.strip():
            return ("venue is required", canonical, None, canonical)
        # 2. UTC timestamps
        signal_ts = self._to_utc(signal.signal_ts, "signal_ts")
        data_ts = self._to_utc(signal.data_ts, "data_ts")
        if signal_ts is None or data_ts is None:
            return ("timestamps must be timezone-aware", canonical, None, canonical)
        # 3. future timestamp
        if signal_ts > now + timedelta(seconds=MAX_FUTURE_SKEW_S):
            return ("signal timestamp is in the future", canonical, None, canonical)
        if data_ts > now + timedelta(seconds=MAX_FUTURE_SKEW_S):
            return ("data timestamp is in the future", canonical, None, canonical)
        # 4. stale data
        age = (now - data_ts).total_seconds()
        if age > self.max_data_age_s:
            return ("stale market data", canonical, None, canonical)
        # 5. price validity
        if signal.reference_price is None or signal.reference_price <= 0:
            return ("invalid reference price", canonical, None, canonical)
        if not signal.reference_price.is_finite():
            return ("invalid reference price", canonical, None, canonical)
        # 6. stop loss direction
        if signal.intent_type is IntentType.ENTRY and signal.stop_price is not None:
            if signal.side is OrderSide.BUY and not (signal.stop_price < signal.reference_price):
                return ("stop loss must be below entry for long", canonical, None, canonical)
            if signal.side is OrderSide.SELL and not (signal.stop_price > signal.reference_price):
                return ("stop loss must be above entry for short", canonical, None, canonical)
        # 7. quantity (finite)
        if signal.quantity_hint is not None:
            if signal.quantity_hint <= 0:
                return ("quantity must be positive", canonical, None, canonical)
            try:
                if not signal.quantity_hint.is_finite():
                    return ("quantity must be finite", canonical, None, canonical)
            except Exception:
                return ("quantity must be finite", canonical, None, canonical)
        # 8. confidence
        try:
            c = float(signal.confidence)
        except (TypeError, ValueError):
            return ("invalid confidence", canonical, None, canonical)
        if c != c or c < 0.0 or c > 1.0:  # NaN check
            return ("invalid confidence", canonical, None, canonical)
        # 9. take profit direction
        if signal.intent_type is IntentType.ENTRY and signal.take_profit_price is not None:
            if signal.side is OrderSide.BUY and not (signal.take_profit_price > signal.reference_price):
                return ("take profit must be above entry for long", canonical, None, canonical)
            if signal.side is OrderSide.SELL and not (signal.take_profit_price < signal.reference_price):
                return ("take profit must be below entry for short", canonical, None, canonical)
        # 10. stop finite
        if signal.stop_price is not None:
            try:
                if not signal.stop_price.is_finite():
                    return ("invalid stop price", canonical, None, canonical)
            except Exception:
                return ("invalid stop price", canonical, None, canonical)
        # 11. expiry positive
        if signal.expires_after_s <= 0:
            return ("invalid expiry", canonical, None, canonical)
        # 8. strategy version
        if signal.strategy_version < 1:
            return ("invalid strategy version", canonical, None, canonical)
        # 9. asset class / market match via resolver
        if self.instrument_resolver is None:
            return ("no instrument resolver", canonical, None, canonical)
        ref = self.instrument_resolver(signal.instrument_id)
        if ref is None:
            return ("unknown instrument", canonical, None, canonical)
        if ref.instrument_id != signal.instrument_id:
            return ("instrument ID mismatch", canonical, ref, canonical)
        if not isinstance(ref.venue, str) or not ref.venue.strip():
            return ("instrument venue missing", canonical, ref, canonical)
        if ref.venue.strip().casefold() != signal.venue.strip().casefold():
            return ("venue mismatch", canonical, ref, canonical)
        if not ref.tradable:
            return ("instrument not tradable", canonical, ref, canonical)
        if ref.asset_class != signal.asset_class:
            return ("asset class mismatch", canonical, ref, canonical)
        if ref.market != signal.market:
            return ("market mismatch", canonical, ref, canonical)
        # canonical symbol check
        if ref.symbol != canonical:
            return ("instrument symbol mismatch", canonical, ref, canonical)
        return (None, canonical, ref, canonical)

    def process(self, signal: Signal) -> CoordinatorResult:
        with self._lock:
            return self._process_unlocked(signal)

    def _process_unlocked(self, signal: Signal) -> CoordinatorResult:
        now = self._now_utc()

        # Paper-only guard
        if self.mode is not Mode.PAPER and not self.live_allowed:
            res = CoordinatorResult(
                status="invalid", signal_id=signal.signal_id, reason="live trading not allowed"
            )
            self._results.append(res)
            self._audit_event("signal.rejected", {"signal_id": signal.signal_id, "reason": res.reason})
            return res

        # Validate
        err, _canonical, ref, _ = self._validate(signal, now)
        if err is not None:
            res = CoordinatorResult(status="invalid", signal_id=signal.signal_id, reason=err)
            self._results.append(res)
            self._audit_event("signal.rejected", {"signal_id": signal.signal_id, "reason": err})
            return res

        # Expiry
        if signal.signal_ts.tzinfo is None:
            signal_ts_utc = signal.signal_ts.replace(tzinfo=UTC)
        else:
            signal_ts_utc = signal.signal_ts.astimezone(UTC)
        expiry = signal_ts_utc + timedelta(seconds=signal.expires_after_s)
        if now > expiry:
            res = CoordinatorResult(status="expired", signal_id=signal.signal_id, reason="signal expired")
            self._results.append(res)
            self._audit_event("signal.expired", {"signal_id": signal.signal_id})
            return res

        # Stale data already checked in validate, but re-check with canonical now
        # Dedup / idempotency (DB-backed via claim)
        claimed = self._claim(signal.signal_id)
        if not claimed:
            res = CoordinatorResult(status="deduped", signal_id=signal.signal_id, reason="duplicate signal")
            self._results.append(res)
            self._audit_event("signal.deduped", {"signal_id": signal.signal_id})
            return res

        # Conflict: opposing side open
        # (kept simple: conflict check not stateful across processes)

        # Build TradeIntent
        signal_bar_ts = signal.signal_ts
        if signal_bar_ts.tzinfo is None:
            signal_bar_ts = signal_bar_ts.replace(tzinfo=UTC)
        else:
            signal_bar_ts = signal_bar_ts.astimezone(UTC)
        as_of = signal.data_ts
        as_of = as_of.replace(tzinfo=UTC) if as_of.tzinfo is None else as_of.astimezone(UTC)

        assert ref is not None
        provenance_signal = {
            "signal_id": signal.signal_id,
            "strategy_id": str(signal.strategy_id),
            "strategy_version": signal.strategy_version,
            "model_ref": signal.model_ref,
            "model_version": signal.model_version,
            "direction_probability": signal.metadata.get("direction_probability"),
            "calibration_ref": signal.metadata.get("calibration_ref"),
            "model_status": signal.metadata.get("model_status"),
            "calibration_status": signal.metadata.get("calibration_status"),
            "model_as_of": signal.metadata.get("model_as_of"),
            "valuation_currency": signal.metadata.get("valuation_currency"),
            "economics_ref": signal.metadata.get("economics_ref"),
            "cost_status": signal.metadata.get("cost_status"),
            "cost_source_ref": signal.metadata.get("cost_source_ref"),
            "cost_as_of": signal.metadata.get("cost_as_of"),
            "liquidity_status": signal.metadata.get("liquidity_status"),
            "liquidity_source_ref": signal.metadata.get("liquidity_source_ref"),
            "liquidity_as_of": signal.metadata.get("liquidity_as_of"),
            "expiry_policy_ref": signal.metadata.get("expiry_policy_ref"),
            "expected_value": signal.metadata.get("expected_value"),
            "expected_risk": signal.metadata.get("expected_risk"),
            "instrument_id": str(ref.instrument_id),
            "venue": ref.venue,
            "data_ts": as_of.isoformat(),
            "source_ref": signal.source_ref,
            "data_snapshot_hash": signal.data_snapshot_hash,
            "reference_price": str(signal.reference_price),
            "entry_price": str(signal.reference_price),
            "stop_price": str(signal.stop_price) if signal.stop_price is not None else None,
            "take_profit_price": str(signal.take_profit_price)
            if signal.take_profit_price is not None
            else None,
            "confidence": signal.confidence,
            "rationale": signal.reason,
            "expiry": expiry.isoformat(),
            "idempotency_key": signal.signal_id,
        }

        try:
            intent = TradeIntent(
                portfolio_id=self.portfolio_id,
                account_id=self.account_id,
                mode=self.mode,
                strategy_id=signal.strategy_id,
                strategy_version=signal.strategy_version,
                instrument_id=ref.instrument_id,
                side=signal.side,
                intent_type=signal.intent_type,
                signal_bar_ts=signal_bar_ts,
                entry_ref_price=signal.reference_price,
                stop_price=signal.stop_price,
                take_profit_price=signal.take_profit_price,
                requested_quantity=signal.quantity_hint,
                signal=provenance_signal,
                as_of=as_of,
            )
        except Exception as exc:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="invalid", signal_id=signal.signal_id, reason=f"intent build failed: {exc}"
            )
            self._results.append(res)
            return res

        self._audit_event(
            "signal.intent_built", {"signal_id": signal.signal_id, "instrument_id": str(ref.instrument_id)}
        )

        # Risk evaluation
        if self.risk_evaluator is None:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="failed", signal_id=signal.signal_id, trade_intent=intent, reason="no risk evaluator"
            )
            self._results.append(res)
            return res
        decision = self.risk_evaluator(intent)
        if decision is None:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=None,
                reason="no risk decision",
            )
            self._results.append(res)
            self._audit_event(
                "signal.risk_rejected", {"signal_id": signal.signal_id, "reason": "no risk decision"}
            )
            return res

        # Verdict allowlist
        if decision.verdict.value not in ALLOWED_VERDICTS:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="verdict not allowed",
            )
            self._results.append(res)
            self._audit_event(
                "signal.risk_rejected", {"signal_id": signal.signal_id, "reason": "verdict not allowed"}
            )
            return res

        if decision.verdict.value == "reject":
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="risk kernel rejected",
            )
            self._results.append(res)
            self._audit_event("signal.risk_rejected", {"signal_id": signal.signal_id})
            return res

        # Decision consistency with the original intent
        if decision.portfolio_id != self.portfolio_id:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="decision portfolio mismatch",
            )
            self._results.append(res)
            return res
        if decision.account_id != self.account_id:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="decision account mismatch",
            )
            self._results.append(res)
            return res
        if decision.mode != self.mode:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="decision mode mismatch",
            )
            self._results.append(res)
            return res
        if decision.decision_ref != intent.idempotency_key:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="decision ref mismatch",
            )
            self._results.append(res)
            return res
        if decision.intent_hash is None:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="missing intent hash",
            )
            self._results.append(res)
            self._audit_event(
                "signal.decision_invalid", {"signal_id": signal.signal_id, "error": "missing intent hash"}
            )
            return res
        # Risk API defaults TradeIntentDraft.order to OrderSpec(); bind exactly the same
        # canonical order specification before allowing execution.
        if decision.intent_hash != trade_intent_hash(intent, OrderSpec()):
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="intent hash mismatch",
            )
            self._results.append(res)
            return res
        # approved quantity consistency is enforced by the risk kernel

        # Signature verification (fail-closed: missing key rejects)
        if self.signing_key is None:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason="missing signing key",
            )
            self._results.append(res)
            self._audit_event(
                "signal.signature_invalid", {"signal_id": signal.signal_id, "error": "missing signing key"}
            )
            return res
        err = verify_decision(decision, self.signing_key, now=now, max_age_s=self.max_decision_age_s)
        if err is not None:
            self._release(signal.signal_id)
            res = CoordinatorResult(
                status="rejected",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason=f"invalid signature: {err}",
            )
            self._results.append(res)
            self._audit_event("signal.signature_invalid", {"signal_id": signal.signal_id, "error": err})
            return res

        # instrument match already enforced via intent

        self._audit_event(
            "signal.risk_approved",
            {"signal_id": signal.signal_id, "decision_id": str(decision.risk_decision_id)},
        )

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
            # Unknown submit: broker may have received the order. Do not release claim.
            res = CoordinatorResult(
                status="unknown_submit",
                signal_id=signal.signal_id,
                trade_intent=intent,
                risk_decision=decision,
                reason=f"submission unknown: {exc}",
            )
            self._results.append(res)
            self._audit_event("signal.submission_failed", {"signal_id": signal.signal_id, "error": str(exc)})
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
        self._audit_event("signal.submitted", {"signal_id": signal.signal_id, "order": order_result})
        return res

    def retry(self, signal: Signal) -> CoordinatorResult:
        # Allow controlled retry of a previously failed/rejected signal.
        return self.process(signal)

    @property
    def results(self) -> list[CoordinatorResult]:
        return list(self._results)

    def reset(self) -> None:
        self._results.clear()

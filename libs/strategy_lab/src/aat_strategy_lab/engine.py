"""Event-driven backtest engine (docs/07 §4).

Execution rules are deliberately conservative:
- A signal produced at the close of bar i is filled at the open of bar i+1.
- Entry/exit prices include one-way costs (half spread + commission + slippage).
- If stop and take-profit are both inside one bar, the stop is assumed to hit first.
- The strategy only sees bars up to the current index (no look-ahead).
- A mandatory CostModel must be supplied; missing model is a hard error.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from aat_core.sizing import position_size
from aat_data.canonical import Bar, bars_data_version

from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.metrics import compute_metrics
from aat_strategy_lab.models import BacktestResult, Trade
from aat_strategy_lab.sandbox import SandboxError, instantiate_strategy

DEFAULT_RISK_PER_TRADE = 0.01
DEFAULT_MAX_DD_HALT = 0.25


def _completed_adr(day_high: dict[date, float], day_low: dict[date, float], current_day: date) -> float:
    completed = sorted(d for d in day_high if d < current_day)
    if len(completed) < 5:
        return 0.0
    last = completed[-20:]
    ranges = [day_high[d] - day_low[d] for d in last]
    return float(sum(ranges) / len(ranges)) if ranges else 0.0


def classify_regime(closes: list[float], index: int) -> str:
    """Simple deterministic regime label used for G11 (not a model prediction)."""
    if index < 50:
        return "sideways"
    recent = closes[max(0, index - 19) : index + 1]
    rets = [recent[j] / recent[j - 1] - 1.0 for j in range(1, len(recent)) if recent[j - 1] > 0]
    vol = math.sqrt(sum(r * r for r in rets) / len(rets)) if rets else 0.0
    sma20 = sum(closes[index - 19 : index + 1]) / 20.0
    sma50 = sum(closes[index - 49 : index + 1]) / 50.0
    if vol > 0.03:
        return "high_volatility"
    if sma20 > sma50 * 1.005:
        return "bull"
    if sma20 < sma50 * 0.995:
        return "bear"
    return "sideways"


@dataclass
class _Position:
    side: str
    entry_price: float
    qty: float
    stop: float
    take_profit: float | None
    entry_index: int
    entry_ts: datetime
    entry_equity: float
    regime: str
    daily_financing_bps: float
    fx_rate: float = 1.0
    open_risk: float = 0.0


def _validate_signal(signal: Any) -> dict[str, Any]:
    if not isinstance(signal, dict):
        raise SandboxError("strategy signal must be a dict or None")
    direction = signal.get("direction")
    if direction not in ("long", "short"):
        raise SandboxError(f"invalid signal direction: {direction!r}")
    stop_distance = float(signal.get("stop_distance", 0.0))
    if stop_distance <= 0 or not math.isfinite(stop_distance):
        raise SandboxError("stop_distance must be positive")
    tp_raw = signal.get("take_profit_distance")
    tp = None if tp_raw is None else float(tp_raw)
    if tp is not None and (tp <= 0 or not math.isfinite(tp)):
        raise SandboxError("take_profit_distance must be positive")
    return {
        "direction": direction,
        "stop_distance": stop_distance,
        "take_profit_distance": tp,
        "rationale_code": str(signal.get("rationale_code", "")),
    }


def _run_symbol(
    symbol: str,
    bars: list[Bar],
    strategy: Any,
    params: dict[str, Any],
    cost: CostModel,
    allocation: float,
    *,
    max_dd_halt: float,
    fx_rate: float = 1.0,
) -> tuple[list[Trade], list[tuple[datetime, float]], bool]:
    state: dict[str, Any] = {}
    position: _Position | None = None
    pending_entry: dict[str, Any] | None = None
    pending_exit: str | None = None
    equity = allocation
    peak = allocation
    halted = False
    trades: list[Trade] = []
    curve: list[tuple[datetime, float]] = []
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    opens: list[float] = []
    volumes: list[float] = []
    timestamps: list[float] = []
    day_high: dict[date, float] = {}
    day_low: dict[date, float] = {}
    risk_per_trade = float(params.get("risk_per_trade", DEFAULT_RISK_PER_TRADE))
    cost_rate = cost.one_way_bps() / 10000.0
    contract_size = float(getattr(cost, "contract_size", 1.0) or 1.0)
    lot_step = float(getattr(cost, "lot_step", 0.01) or 0.01)
    min_volume = float(getattr(cost, "min_volume", 0.0) or 0.0)
    max_volume = float(getattr(cost, "max_volume", 0.0) or 0.0)
    daily_loss_limit_pct = float(params.get("daily_loss_limit_pct", 0.0) or 0.0)
    max_open_risk_pct = float(params.get("max_open_risk_pct", 0.0) or 0.0)
    kill_switch = bool(params.get("kill_switch", False))
    fx = float(fx_rate) if fx_rate and fx_rate > 0 else 1.0
    # Daily loss is measured against the equity observed at the first bar
    # of each trading day, rather than a moving percentage of current equity.
    daily_start_equity: dict[date, float] = {}
    daily_realized: dict[date, float] = {}
    open_risk_total = 0.0

    def _close_position(bar: Bar, index: int, raw_price: float, reason: str) -> None:
        nonlocal position, equity, open_risk_total
        assert position is not None
        if position.side == "long":
            exit_price = raw_price * (1.0 - cost_rate)
            pnl_quote = position.qty * (exit_price - position.entry_price)
        else:
            exit_price = raw_price * (1.0 + cost_rate)
            pnl_quote = position.qty * (position.entry_price - exit_price)
        held = index - position.entry_index
        elapsed_days = max((bar.ts - position.entry_ts).total_seconds(), 0.0) / 86400.0
        financing = (
            position.qty * position.entry_price * position.daily_financing_bps / 10000.0 * elapsed_days
        )
        # Positive rates are charges; negative swap rates are credits.
        pnl_quote -= financing
        # Convert quote-currency P&L to account currency.
        pnl = pnl_quote * position.fx_rate
        equity += pnl
        d = bar.ts.date()
        daily_realized[d] = daily_realized.get(d, 0.0) + pnl
        open_risk_total = max(0.0, open_risk_total - position.open_risk)
        trades.append(
            Trade(
                symbol=symbol,
                side=position.side,
                entry_ts=position.entry_ts,
                exit_ts=bar.ts,
                entry_price=position.entry_price,
                exit_price=exit_price,
                qty=position.qty,
                fx_rate=position.fx_rate,
                pnl=pnl,
                return_pct=pnl / position.entry_equity if position.entry_equity > 0 else 0.0,
                pnl_pct_equity=pnl / position.entry_equity if position.entry_equity > 0 else 0.0,
                bars_held=held,
                exit_reason=reason,
                regime=position.regime,
                year=bar.ts.year,
            )
        )
        position = None

    for i, bar in enumerate(bars):
        o, h, low, c = float(bar.open), float(bar.high), float(bar.low), float(bar.close)
        closes.append(c)
        highs.append(h)
        lows.append(low)
        opens.append(o)
        volumes.append(float(bar.volume or 0.0))
        timestamps.append(bar.ts.timestamp())
        d = bar.ts.date()
        daily_start_equity.setdefault(d, equity)
        if d not in day_high or h > day_high[d]:
            day_high[d] = h
        if d not in day_low or low < day_low[d]:
            day_low[d] = low

        # 1) pending exit from the previous close executes at this open (adverse cost).
        if pending_exit is not None and position is not None:
            _close_position(bar, i, o, pending_exit)
            pending_exit = None

        # 2) pending entry from the previous close executes at this open.
        if pending_entry is not None and position is None and not halted and not kill_switch:
            sig = pending_entry
            stop_distance = sig["stop_distance"]
            if sig["direction"] == "long":
                entry_price = o * (1.0 + cost_rate)
                stop = entry_price - stop_distance
                tp = entry_price + sig["take_profit_distance"] if sig["take_profit_distance"] else None
            else:
                entry_price = o * (1.0 - cost_rate)
                stop = entry_price + stop_distance
                tp = entry_price - sig["take_profit_distance"] if sig["take_profit_distance"] else None
            # Risk gates: daily loss limit.
            d = bar.ts.date()
            day_pnl = daily_realized.get(d, 0.0)
            daily_loss_limit_amount = (
                daily_start_equity.get(d, equity) * (daily_loss_limit_pct / 100.0)
                if daily_loss_limit_pct > 0
                else 0.0
            )
            # Include the current account equity change for the day, not only
            # closed-trade P&L. This engine is single-symbol until portfolio
            # synchronization is implemented, so this is the account equity.
            day_equity_pnl = equity - daily_start_equity.get(d, equity)
            daily_loss_breached = (
                daily_loss_limit_pct > 0 and min(day_pnl, day_equity_pnl) <= -daily_loss_limit_amount
            )
            # Sizing via risk kernel (floors to lot_step, never exceeds risk).
            qty = 0.0
            if not daily_loss_breached and entry_price > 0 and stop_distance > 0 and equity > 0:
                try:
                    # Budget the expected round-trip execution costs inside the
                    # risk amount. The protective stop remains at its strategy
                    # price; only the sizing distance is widened for costs.
                    effective_distance = stop_distance + (entry_price * cost_rate * 2.0)
                    sizing_stop = (
                        entry_price - effective_distance
                        if sig["direction"] == "long"
                        else entry_price + effective_distance
                    )
                    q = position_size(
                        equity=Decimal(str(equity)),
                        risk_pct=Decimal(str(risk_per_trade * 100.0)),
                        entry_price=Decimal(str(entry_price)),
                        stop_price=Decimal(str(sizing_stop)),
                        contract_size=Decimal(str(contract_size)),
                        lot_step=Decimal(str(lot_step)),
                        fx_rate_quote_to_base=Decimal(str(fx)),
                    )
                    qty = float(q)
                except Exception:
                    qty = 0.0
                # Cash-only buying-power cap in account currency. Quantity is
                # expressed in lots/units and contract_size must be included.
                notional_per_unit = entry_price * contract_size * fx
                if notional_per_unit > 0:
                    qty = min(qty, equity / notional_per_unit)
                # Enforce volume bounds without violating lot_step.
                if max_volume > 0 and qty > max_volume:
                    qty = max_volume
                qty = math.floor((qty + 1e-12) / lot_step) * lot_step
                if min_volume > 0 and qty > 0 and qty < min_volume:
                    qty = 0.0
                # Open-risk cap.
                new_open_risk = qty * stop_distance * contract_size * fx
                if max_open_risk_pct > 0 and (open_risk_total + new_open_risk) > (
                    equity * max_open_risk_pct / 100.0
                ):
                    qty = 0.0
            if qty > 0 and equity > 0:
                new_open_risk = qty * stop_distance * contract_size * fx
                open_risk_total += new_open_risk
                position = _Position(
                    side=sig["direction"],
                    entry_price=entry_price,
                    qty=qty,
                    stop=stop,
                    take_profit=tp,
                    entry_index=i,
                    entry_ts=bar.ts,
                    entry_equity=equity,
                    regime=classify_regime(closes, i),
                    daily_financing_bps=cost.daily_financing_bps,
                    fx_rate=fx,
                    open_risk=new_open_risk,
                )
            pending_entry = None

        # 3) intrabar protective stop / take profit (stop is checked first, conservative).
        if position is not None:
            if position.side == "long":
                if low <= position.stop:
                    gap_price = o if o < position.stop else position.stop
                    _close_position(bar, i, gap_price, "stop")
                elif position.take_profit is not None and h >= position.take_profit:
                    gap_price = o if o > position.take_profit else position.take_profit
                    _close_position(bar, i, gap_price, "take_profit")
            else:
                if h >= position.stop:
                    gap_price = o if o > position.stop else position.stop
                    _close_position(bar, i, gap_price, "stop")
                elif position.take_profit is not None and low <= position.take_profit:
                    gap_price = o if o < position.take_profit else position.take_profit
                    _close_position(bar, i, gap_price, "take_profit")

        # 4) mark-to-market at close for the equity curve.
        mark = equity
        if position is not None:
            if position.side == "long":
                unrealized_quote = position.qty * (c - position.entry_price)
            else:
                unrealized_quote = position.qty * (position.entry_price - c)
            elapsed_days = max((bar.ts - position.entry_ts).total_seconds(), 0.0) / 86400.0
            accrued_financing_quote = (
                position.qty * position.entry_price * position.daily_financing_bps / 10000.0 * elapsed_days
            )
            mark += (unrealized_quote - accrued_financing_quote) * position.fx_rate

        # 5) strategy sees only history up to the current bar (inclusive close).
        ctx: dict[str, Any] = {
            "symbol": symbol,
            "index": i,
            "closes": closes,
            "highs": highs,
            "lows": lows,
            "opens": opens,
            "volumes": volumes,
            "timestamps": timestamps,
            "state": state,
            "in_position": position is not None,
            "side": position.side if position is not None else None,
            "bars_held": (i - position.entry_index) if position is not None else 0,
        }
        raw_signal = strategy.on_bar(ctx)
        if raw_signal is not None and position is None and not halted:
            pending_entry = _validate_signal(raw_signal)
        if position is not None:
            raw_exit = strategy.on_position(ctx)
            if raw_exit is not None:
                if not isinstance(raw_exit, dict) or raw_exit.get("action") != "exit":
                    raise SandboxError("on_position must return {'action': 'exit', ...} or None")
                pending_exit = str(raw_exit.get("reason", "signal"))

        # 6) safe mode: drawdown halt stops new entries.
        if mark > peak:
            peak = mark
        if peak > 0 and (peak - mark) / peak >= max_dd_halt:
            halted = True
        curve.append((bar.ts, mark))

    if position is not None and bars:
        _close_position(bars[-1], len(bars) - 1, float(bars[-1].close), "end")
        if curve:
            curve[-1] = (bars[-1].ts, equity)
    return trades, curve, halted


def run_backtest(
    bars_by_symbol: dict[str, list[Bar]],
    strategy_code: str,
    params: dict[str, Any],
    cost_model: CostModel,
    *,
    initial_equity: float = 10000.0,
    data_version: str = "",
    strategy_id: str = "",
    version: int = 0,
    max_dd_halt: float = DEFAULT_MAX_DD_HALT,
    fx_rate: float | dict[str, float] | None = None,
) -> BacktestResult:
    if not isinstance(cost_model, CostModel):
        raise ValueError("cost_model is required for every backtest")
    if not bars_by_symbol:
        raise ValueError("bars_by_symbol must not be empty")
    symbols = sorted(symbol for symbol, bars in bars_by_symbol.items() if bars)
    if not symbols:
        raise ValueError("no bars in dataset")
    if cost_model.asset_class.lower() == "forex" and fx_rate is None:
        raise ValueError(
            "forex backtests require an explicit quote-to-account FX conversion rate; "
            "implicit fx_rate=1.0 is unsafe"
        )
    if len(symbols) > 1:
        from aat_strategy_lab.portfolio_engine import run_portfolio_backtest

        return run_portfolio_backtest(
            bars_by_symbol,
            strategy_code,
            params,
            cost_model,
            initial_equity=initial_equity,
            data_version=data_version,
            strategy_id=strategy_id,
            version=version,
            max_dd_halt=max_dd_halt,
            fx_rate=fx_rate,
        )
    allocation = initial_equity
    code_hash = hashlib.sha256(strategy_code.encode("utf-8")).hexdigest()
    all_trades: list[Trade] = []
    per_symbol_curves: dict[str, list[tuple[datetime, float]]] = {}
    halted_any = False
    all_ts: set[datetime] = set()
    for symbol in symbols:
        strategy = instantiate_strategy(strategy_code, params)
        if isinstance(fx_rate, dict):
            if symbol not in fx_rate:
                raise ValueError(f"missing quote-to-account FX rate for {symbol}")
            sym_fx = float(fx_rate[symbol])
        elif fx_rate is None:
            sym_fx = 1.0
        else:
            sym_fx = float(fx_rate)
        if not math.isfinite(sym_fx) or sym_fx <= 0:
            raise ValueError(f"FX conversion rate for {symbol} must be finite and positive")
        trades, curve, halted = _run_symbol(
            symbol,
            bars_by_symbol[symbol],
            strategy,
            params,
            cost_model,
            allocation,
            max_dd_halt=max_dd_halt,
            fx_rate=sym_fx,
        )
        all_trades.extend(trades)
        per_symbol_curves[symbol] = curve
        halted_any = halted_any or halted
        all_ts.update(ts for ts, _ in curve)
    timestamps = sorted(all_ts)
    last_value = {symbol: allocation for symbol in symbols}
    aggregated: list[tuple[datetime, float]] = []
    index_by_symbol = {symbol: 0 for symbol in symbols}
    curves = {symbol: per_symbol_curves[symbol] for symbol in symbols}
    for ts in timestamps:
        total = 0.0
        for symbol in symbols:
            curve = curves[symbol]
            idx = index_by_symbol[symbol]
            while idx < len(curve) and curve[idx][0] <= ts:
                last_value[symbol] = curve[idx][1]
                idx += 1
            index_by_symbol[symbol] = idx
            total += last_value[symbol]
        aggregated.append((ts, total))
    all_trades.sort(key=lambda t: (t.exit_ts, t.symbol))
    metrics = compute_metrics(aggregated, all_trades, initial_equity, asset_class=cost_model.asset_class)
    start = aggregated[0][0]
    end = aggregated[-1][0]
    if not data_version:
        h = hashlib.sha256()
        for symbol in symbols:
            h.update(symbol.encode())
            h.update(bars_data_version(bars_by_symbol[symbol]).encode())
        data_version = h.hexdigest()[:32]
    return BacktestResult(
        trades=all_trades,
        equity_curve=aggregated,
        metrics=metrics,
        data_version=data_version,
        symbols=symbols,
        start=start,
        end=end,
        cost_model=cost_model.as_dict(),
        params=dict(params),
        halted=halted_any,
        initial_equity=initial_equity,
        code_hash=code_hash,
    )


def result_fingerprint(result: BacktestResult) -> str:
    """Stable hash of metrics + trades; used by golden and reproducibility tests."""
    material = {
        "metrics": {k: v for k, v in result.metrics.items() if isinstance(v, int | float | str | list)},
        "trades": [t.as_dict() for t in result.trades],
        "equity": [(ts.isoformat(), round(v, 6)) for ts, v in result.equity_curve],
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

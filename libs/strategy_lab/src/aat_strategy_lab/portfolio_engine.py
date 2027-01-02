"""Timestamp-synchronized shared-account portfolio backtest.

The module is intentionally isolated from the single-symbol engine path. It
uses one cash/equity balance, one drawdown state and one open-risk budget across
all symbols. Events at equal timestamps are processed in lexical symbol order;
that tie-break is deterministic and is part of the execution contract.
"""

from __future__ import annotations

import hashlib
import math
from datetime import date, datetime
from typing import Any

from aat_data.canonical import Bar, bars_data_version

from aat_strategy_lab.costs import CostModel
from aat_strategy_lab.market_context import BacktestMarketContext
from aat_strategy_lab.metrics import compute_metrics
from aat_strategy_lab.models import BacktestResult, Trade
from aat_strategy_lab.risk_adapter import new_risk_gate_stats, record_risk_gate_evaluation
from aat_strategy_lab.sandbox import instantiate_strategy


def run_portfolio_backtest(
    bars_by_symbol: dict[str, list[Bar]],
    strategy_code: str,
    params: dict[str, Any],
    cost_model: CostModel,
    *,
    initial_equity: float,
    data_version: str,
    strategy_id: str,
    version: int,
    max_dd_halt: float,
    fx_rate: float | dict[str, float] | None,
    market_context: BacktestMarketContext | None = None,
    session_context_by_symbol: dict[str, dict[datetime | str, dict[str, Any]]] | None = None,
) -> BacktestResult:
    # Import at call time: engine.py delegates here only for multi-symbol runs.
    from aat_strategy_lab.engine import (
        _Position,
        _session_context_for_bar,
        _validate_protective_prices,
        _validate_signal,
        classify_regime,
    )

    strategy_family = params.get("strategy_family")
    if not isinstance(strategy_family, str) or not strategy_family.strip():
        raise ValueError("strategy_family is required for every portfolio backtest")
    symbols = sorted(symbol for symbol, rows in bars_by_symbol.items() if rows)
    if len(symbols) < 2:
        raise ValueError("portfolio engine requires at least two non-empty symbols")
    if not math.isfinite(initial_equity) or initial_equity <= 0:
        raise ValueError("initial_equity must be finite and positive")
    asset_class = cost_model.asset_class.strip().lower()
    if asset_class in {"forex", "gold", "crypto"} and market_context is None:
        metadata = (
            "effective broker contract specifications"
            if asset_class in {"forex", "gold"}
            else "explicit venue-specific instrument and cost metadata"
        )
        raise ValueError(
            f"{asset_class} portfolio backtests require a point-in-time BacktestMarketContext with {metadata}"
        )

    if market_context is not None and fx_rate is not None:
        raise ValueError("provide either market_context or fx_rate, not both")
    if market_context is not None and set(symbols) - set(market_context.instruments):
        missing = sorted(set(symbols) - set(market_context.instruments))
        raise ValueError(f"market context is missing instruments: {missing}")

    normalized: dict[str, list[Bar]] = {}
    fx_by_symbol: dict[str, float] = {}
    cost_by_symbol: dict[str, CostModel] = {}
    for symbol in symbols:
        rows = sorted(bars_by_symbol[symbol], key=lambda bar: bar.ts)
        if any(rows[i].ts >= rows[i + 1].ts for i in range(len(rows) - 1)):
            raise ValueError(f"bars for {symbol} must have unique, increasing timestamps")
        normalized[symbol] = rows
        cost_by_symbol[symbol] = market_context.cost_for(symbol) if market_context else cost_model
        if cost_by_symbol[symbol].asset_class.lower() != cost_model.asset_class.lower():
            raise ValueError(f"cost model asset class mismatch for {symbol}")
        if market_context is not None:
            rate = market_context.fx_rate_for(symbol, as_of=rows[0].ts)
        elif isinstance(fx_rate, dict):
            if symbol not in fx_rate:
                raise ValueError(f"missing quote-to-account FX rate for {symbol}")
            rate = float(fx_rate[symbol])
        elif fx_rate is None:
            rate = 1.0
        else:
            rate = float(fx_rate)
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError(f"FX conversion rate for {symbol} must be finite and positive")
        fx_by_symbol[symbol] = rate

    def cost_rate_for(symbol: str) -> float:
        return cost_by_symbol[symbol].one_way_bps() / 10000.0

    kill_switch = bool(params.get("kill_switch", False))

    runtime: dict[str, dict[str, Any]] = {}
    all_timestamps: set[datetime] = set()
    for symbol in symbols:
        rows = normalized[symbol]
        all_timestamps.update(bar.ts for bar in rows)
        runtime[symbol] = {
            "bars": rows,
            "index": 0,
            "strategy": instantiate_strategy(strategy_code, params),
            "state": {},
            "position": None,
            "pending_entry": None,
            "pending_exit": None,
            "last_close": None,
            "closes": [],
            "highs": [],
            "lows": [],
            "opens": [],
            "volumes": [],
            "timestamps": [],
        }

    cash_equity = initial_equity
    peak_equity = initial_equity
    halted = False
    trades: list[Trade] = []
    equity_curve: list[tuple[datetime, float]] = []
    risk_gate = new_risk_gate_stats()
    daily_start_equity: dict[date, float] = {}
    daily_realized: dict[date, float] = {}

    def mark_price(symbol: str, ts: datetime, *, at_open: bool) -> float | None:
        state = runtime[symbol]
        idx = state["index"]
        rows = state["bars"]
        if idx < len(rows) and rows[idx].ts == ts and at_open:
            return float(rows[idx].open)
        last_close = state["last_close"]
        return float(last_close) if last_close is not None else None

    def marked_equity(ts: datetime, *, at_open: bool) -> float:
        value = cash_equity
        for symbol in symbols:
            position = runtime[symbol]["position"]
            if position is None:
                continue
            mark = mark_price(symbol, ts, at_open=at_open)
            if mark is None:
                continue
            contract_size = float(cost_by_symbol[symbol].contract_size)
            quote_pnl = (
                position.qty * contract_size * (mark - position.entry_price)
                if position.side == "long"
                else position.qty * contract_size * (position.entry_price - mark)
            )
            elapsed = max((ts - position.entry_ts).total_seconds(), 0.0) / 86400.0
            financing = (
                position.qty
                * contract_size
                * position.entry_price
                * position.daily_financing_bps
                / 10000.0
                * elapsed
            )
            mark_fx = market_context.fx_rate_for(symbol, as_of=ts) if market_context else position.fx_rate
            value += (quote_pnl - financing) * mark_fx
        return value

    def gross_exposure(ts: datetime) -> float:
        total = 0.0
        for symbol in symbols:
            position = runtime[symbol]["position"]
            if position is None:
                continue
            mark = mark_price(symbol, ts, at_open=True)
            if mark is not None:
                mark_fx = market_context.fx_rate_for(symbol, as_of=ts) if market_context else position.fx_rate
                total += abs(position.qty * mark * float(cost_by_symbol[symbol].contract_size) * mark_fx)
        return total

    def open_risk() -> float:
        return sum(
            float(state["position"].open_risk) for state in runtime.values() if state["position"] is not None
        )

    def close_position(symbol: str, bar: Bar, raw_price: float, reason: str) -> None:
        nonlocal cash_equity
        state = runtime[symbol]
        position = state["position"]
        if position is None:
            return
        cost_rate = cost_rate_for(symbol)
        if position.side == "long":
            exit_price = raw_price * (1.0 - cost_rate)
            contract_size = float(cost_by_symbol[symbol].contract_size)
            pnl_quote = position.qty * contract_size * (exit_price - position.entry_price)
        else:
            exit_price = raw_price * (1.0 + cost_rate)
            contract_size = float(cost_by_symbol[symbol].contract_size)
            pnl_quote = position.qty * contract_size * (position.entry_price - exit_price)
        elapsed = max((bar.ts - position.entry_ts).total_seconds(), 0.0) / 86400.0
        financing = (
            position.qty
            * contract_size
            * position.entry_price
            * position.daily_financing_bps
            / 10000.0
            * elapsed
        )
        close_fx = market_context.fx_rate_for(symbol, as_of=bar.ts) if market_context else position.fx_rate
        pnl = (pnl_quote - financing) * close_fx
        cash_equity += pnl
        day = bar.ts.date()
        daily_realized[day] = daily_realized.get(day, 0.0) + pnl
        held = int(state["index"])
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
                bars_held=held - position.entry_index,
                exit_reason=reason,
                regime=position.regime,
                year=bar.ts.year,
            )
        )
        state["position"] = None

    for ts in sorted(all_timestamps):
        active: list[str] = []
        # Load only bars actually available at this event time. No synthetic bars
        # are inserted for symbols that did not trade at this timestamp.
        for symbol in symbols:
            state = runtime[symbol]
            idx = state["index"]
            rows = state["bars"]
            if idx >= len(rows) or rows[idx].ts != ts:
                continue
            bar = rows[idx]
            active.append(symbol)
            state["closes"].append(float(bar.close))
            state["highs"].append(float(bar.high))
            state["lows"].append(float(bar.low))
            state["opens"].append(float(bar.open))
            state["volumes"].append(float(bar.volume or 0.0))
            state["timestamps"].append(bar.ts.timestamp())
            day = ts.date()
            daily_start_equity.setdefault(day, marked_equity(ts, at_open=True))

        # Exit orders execute before new entries at a shared timestamp.
        for symbol in active:
            state = runtime[symbol]
            bar = state["bars"][state["index"]]
            if state["pending_exit"] is not None and state["position"] is not None:
                close_position(symbol, bar, float(bar.open), str(state["pending_exit"]))
                state["pending_exit"] = None

        # Entries share one account balance, cash reserve and open-risk budget.
        # Lexical symbol order is the deterministic tie-break for simultaneous signals.
        for symbol in active:
            state = runtime[symbol]
            bar = state["bars"][state["index"]]
            signal = state["pending_entry"]
            if signal is None or state["position"] is not None:
                continue
            if halted or kill_switch:
                state["pending_entry"] = None
                continue
            entry_raw = float(bar.open)
            if entry_raw <= 0:
                state["pending_entry"] = None
                continue
            cost = cost_by_symbol[symbol]
            cost_rate = cost_rate_for(symbol)
            contract_size = float(cost.contract_size)
            lot_step = float(cost.lot_step)
            min_volume = float(cost.min_volume)
            max_volume = float(cost.max_volume)
            if signal["direction"] == "long":
                entry_price = entry_raw * (1.0 + cost_rate)
            else:
                entry_price = entry_raw * (1.0 - cost_rate)
            account_equity = marked_equity(ts, at_open=True)
            day_start = daily_start_equity[ts.date()]
            rate = market_context.fx_rate_for(symbol, as_of=ts) if market_context else fx_by_symbol[symbol]
            from aat_strategy_lab.risk_adapter import evaluate_backtest_entry

            signal_ts = signal.get("_signal_bar_ts", ts)
            timeframe_seconds = (
                max(1, int((bar.ts - state["bars"][state["index"] - 1].ts).total_seconds()))
                if state["index"] > 0
                else 1
            )
            stop = (
                entry_price - signal["stop_distance"]
                if signal["direction"] == "long"
                else entry_price + signal["stop_distance"]
            )
            tp_distance = signal["take_profit_distance"]
            tp = None
            if tp_distance is not None:
                tp = entry_price + tp_distance if signal["direction"] == "long" else entry_price - tp_distance
            _validate_protective_prices(signal["direction"], entry_price, stop, tp)
            stop_for_risk = (
                entry_price - (signal["stop_distance"] + entry_price * cost_rate * 2.0)
                if signal["direction"] == "long"
                else entry_price + (signal["stop_distance"] + entry_price * cost_rate * 2.0)
            )
            _validate_protective_prices(signal["direction"], entry_price, stop_for_risk, tp)
            open_positions = []
            for open_symbol, open_state in runtime.items():
                open_position = open_state["position"]
                if open_position is None:
                    continue
                mark_price_value = mark_price(open_symbol, ts, at_open=True) or open_position.entry_price
                open_fx = (
                    market_context.fx_rate_for(open_symbol, as_of=ts)
                    if market_context
                    else open_position.fx_rate
                )
                open_positions.append(
                    {
                        "symbol": open_symbol,
                        "family": strategy_family,
                        "strategy_id": strategy_id,
                        "side": open_position.side,
                        "quantity": open_position.qty,
                        "notional": abs(
                            open_position.qty
                            * mark_price_value
                            * float(cost_by_symbol[open_symbol].contract_size)
                            * open_fx
                        ),
                        "open_risk": open_position.open_risk * open_fx / open_position.fx_rate,
                    }
                )
            evaluation = evaluate_backtest_entry(
                symbol=symbol,
                signal={
                    "direction": signal["direction"],
                    "entry_price": entry_price,
                    "stop_price": stop_for_risk,
                    "take_profit_price": (
                        entry_price + signal["take_profit_distance"]
                        if signal["take_profit_distance"] is not None and signal["direction"] == "long"
                        else entry_price - signal["take_profit_distance"]
                        if signal["take_profit_distance"] is not None
                        else None
                    ),
                },
                signal_bar_ts=signal_ts,
                timeframe_seconds=timeframe_seconds,
                family=params.get("strategy_family"),
                regime=classify_regime(state["closes"], max(0, state["index"] - 1)),
                equity=account_equity,
                start_equity=day_start,
                realized_pnl=daily_realized.get(ts.date(), 0.0),
                unrealized_pnl=account_equity - cash_equity,
                peak_equity=peak_equity,
                strategy_id=strategy_id,
                strategy_version=version,
                cost_model=cost,
                instrument_spec=market_context.instrument_for(symbol) if market_context else None,
                params=params,
                fx_rate=rate,
                open_positions=open_positions,
                allowed_symbols=tuple(symbols),
            )
            record_risk_gate_evaluation(risk_gate, evaluation)
            qty = float(evaluation.approved_quantity or 0.0)
            if evaluation.halted:
                halted = True
            notional_per_unit = entry_price * contract_size * rate
            available_cash = max(0.0, account_equity - gross_exposure(ts))
            if notional_per_unit > 0:
                qty = min(qty, available_cash / notional_per_unit)
            if max_volume > 0:
                qty = min(qty, max_volume)
            qty = math.floor((qty + 1e-12) / lot_step) * lot_step
            if min_volume > 0 and 0 < qty < min_volume:
                qty = 0.0
            if qty > 0:
                risk_value = qty * signal["stop_distance"] * contract_size * rate
                state["position"] = _Position(
                    side=signal["direction"],
                    entry_price=entry_price,
                    qty=qty,
                    stop=stop,
                    take_profit=tp,
                    entry_index=state["index"],
                    entry_ts=ts,
                    entry_equity=account_equity,
                    regime=classify_regime(state["closes"], len(state["closes"]) - 1),
                    daily_financing_bps=cost.daily_financing_bps,
                    fx_rate=rate,
                    open_risk=risk_value,
                )
            state["pending_entry"] = None

        # Intrabar stop/target processing follows the same conservative stop-first rule.
        for symbol in active:
            state = runtime[symbol]
            bar = state["bars"][state["index"]]
            position = state["position"]
            if position is not None:
                high, low, opening = float(bar.high), float(bar.low), float(bar.open)
                if position.side == "long":
                    if low <= position.stop:
                        close_position(
                            symbol, bar, opening if opening < position.stop else position.stop, "stop"
                        )
                    elif position.take_profit is not None and high >= position.take_profit:
                        close_position(
                            symbol,
                            bar,
                            opening if opening > position.take_profit else position.take_profit,
                            "take_profit",
                        )
                else:
                    if high >= position.stop:
                        close_position(
                            symbol, bar, opening if opening > position.stop else position.stop, "stop"
                        )
                    elif position.take_profit is not None and low <= position.take_profit:
                        close_position(
                            symbol,
                            bar,
                            opening if opening < position.take_profit else position.take_profit,
                            "take_profit",
                        )

        # Strategies receive their own symbol history, after this bar has closed.
        for symbol in active:
            state = runtime[symbol]
            bar = state["bars"][state["index"]]
            state["last_close"] = float(bar.close)
            context = {
                "symbol": symbol,
                "index": state["index"],
                "closes": state["closes"],
                "highs": state["highs"],
                "lows": state["lows"],
                "opens": state["opens"],
                "volumes": state["volumes"],
                "timestamps": state["timestamps"],
                "state": state["state"],
                "in_position": state["position"] is not None,
                "side": state["position"].side if state["position"] is not None else None,
                "bars_held": (
                    state["index"] - state["position"].entry_index if state["position"] is not None else 0
                ),
                "session_context": _session_context_for_bar(session_context_by_symbol, symbol, bar.ts),
            }
            raw_signal = state["strategy"].on_bar(context)
            if raw_signal is not None and state["position"] is None:
                risk_gate["signals_generated"] += 1
                if not halted:
                    state["pending_entry"] = _validate_signal(raw_signal)
                    state["pending_entry"]["_signal_bar_ts"] = bar.ts
            if state["position"] is not None:
                raw_exit = state["strategy"].on_position(context)
                if raw_exit is not None:
                    if not isinstance(raw_exit, dict) or raw_exit.get("action") != "exit":
                        raise ValueError("on_position must return {'action': 'exit', ...} or None")
                    state["pending_exit"] = str(raw_exit.get("reason", "signal"))

            if state["index"] == len(state["bars"]) - 1 and state["position"] is not None:
                close_position(symbol, bar, float(bar.close), "end")
            state["index"] += 1

        mark = marked_equity(ts, at_open=False)
        if mark > peak_equity:
            peak_equity = mark
        if peak_equity > 0 and (peak_equity - mark) / peak_equity >= max_dd_halt:
            halted = True
        equity_curve.append((ts, mark))

    trades.sort(key=lambda trade: (trade.exit_ts, trade.entry_ts, trade.symbol))
    code_hash = hashlib.sha256(strategy_code.encode("utf-8")).hexdigest()
    if not data_version:
        digest = hashlib.sha256()
        for symbol in symbols:
            digest.update(symbol.encode())
            digest.update(bars_data_version(normalized[symbol]).encode())
        data_version = digest.hexdigest()[:32]
    metrics = compute_metrics(equity_curve, trades, initial_equity, asset_class=cost_model.asset_class)
    metrics["risk_gate"] = risk_gate
    return BacktestResult(
        trades=trades,
        equity_curve=equity_curve,
        metrics=metrics,
        data_version=data_version,
        symbols=symbols,
        start=equity_curve[0][0],
        end=equity_curve[-1][0],
        cost_model={
            **cost_model.as_dict(),
            "per_symbol": {symbol: model.as_dict() for symbol, model in cost_by_symbol.items()},
        },
        params=dict(params),
        halted=halted,
        initial_equity=initial_equity,
        code_hash=code_hash,
    )

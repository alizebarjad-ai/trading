"""Generated strategy (deterministic template; do not edit by hand)."""

MANIFEST = {'asset_class': 'equity', 'entrypoint': 'strategy.py:TradingStrategy', 'family': 'breakout', 'generator': 'strategy_generator:v1', 'name': 'auto_breakout_equity', 'params': {'atr_period': 14, 'atr_stop': 2.0, 'ema_exit': 20, 'lookback': 20, 'max_bars': 30, 'risk_per_trade': 0.01, 'rsi_buy': 80.0, 'rsi_period': 14, 'rsi_sell': 20.0, 'take_profit_atr': 4.0}, 'rationale': '{"family": "breakout", "hypothesis": {"avg_total_return": 30.749998905503848, "avg_trend_fraction": 0.2733333333333333, "avg_volatility": 0.02005280696704397, "chosen_family": "breakout"}}', 'template': 'breakout'}

class TradingStrategy:
    params_schema = {'additionalProperties': False, 'default': {'atr_period': 14, 'atr_stop': 2.0, 'ema_exit': 20, 'lookback': 20, 'max_bars': 30, 'risk_per_trade': 0.01, 'rsi_buy': 80.0, 'rsi_period': 14, 'rsi_sell': 20.0, 'take_profit_atr': 4.0}, 'properties': {'atr_period': {'maximum': 21, 'minimum': 7, 'type': 'integer'}, 'atr_stop': {'maximum': 4.0, 'minimum': 1.0, 'type': 'number'}, 'ema_exit': {'maximum': 40, 'minimum': 10, 'type': 'integer'}, 'lookback': {'maximum': 60, 'minimum': 10, 'type': 'integer'}, 'max_bars': {'maximum': 60, 'minimum': 10, 'type': 'integer'}, 'risk_per_trade': {'maximum': 0.02, 'minimum': 0.002, 'type': 'number'}, 'rsi_buy': {'maximum': 85.0, 'minimum': 50.0, 'type': 'number'}, 'rsi_period': {'maximum': 21, 'minimum': 7, 'type': 'integer'}, 'rsi_sell': {'maximum': 50.0, 'minimum': 15.0, 'type': 'number'}, 'take_profit_atr': {'maximum': 8.0, 'minimum': 2.0, 'type': 'number'}}, 'type': 'object'}
    DEFAULTS = {'atr_period': 14, 'atr_stop': 2.0, 'ema_exit': 20, 'lookback': 20, 'max_bars': 30, 'risk_per_trade': 0.01, 'rsi_buy': 80.0, 'rsi_period': 14, 'rsi_sell': 20.0, 'take_profit_atr': 4.0}

    def __init__(self, params):
        merged = dict(self.DEFAULTS)
        if params:
            for k in params:
                if k in merged:
                    merged[k] = params[k]
        self.p = merged

    def _update(self, ctx):
        closes = ctx["closes"]
        highs = ctx["highs"]
        lows = ctx["lows"]
        st = ctx["state"]
        p = self.p
        i = ctx["index"]
        c = closes[-1]
        h = highs[-1]
        l = lows[-1]
        if i == 0 or "ema_fast" not in st:
            st["ema_fast"] = c
            st["ema_slow"] = c
            st["ema_exit"] = c
            st["prev_fast"] = c
            st["prev_slow"] = c
            st["prev_close"] = c
            st["rsi_avg_gain"] = 0.0
            st["rsi_avg_loss"] = 0.0
            st["rsi_gain_sum"] = 0.0
            st["rsi_loss_sum"] = 0.0
            st["atr"] = h - l
            st["atr_sum"] = h - l
            st["rsi_prev"] = c
            st["bars_seen"] = 1
            st["rsi"] = 50.0
            st["cross_up"] = False
            st["cross_down"] = False
            return
        af = 2.0 / (p["fast"] + 1.0) if "fast" in p else 0.0
        aslow = 2.0 / (p["slow"] + 1.0) if "slow" in p else 0.0
        if af > 0.0:
            st["ema_fast"] = st["ema_fast"] + af * (c - st["ema_fast"])
            st["ema_slow"] = st["ema_slow"] + aslow * (c - st["ema_slow"])
        if "ema_exit" in p:
            ae = 2.0 / (p["ema_exit"] + 1.0)
            st["ema_exit"] = st["ema_exit"] + ae * (c - st["ema_exit"])
        delta = c - st["rsi_prev"]
        gain = delta if delta > 0 else 0.0
        loss = -delta if delta < 0 else 0.0
        n = st["bars_seen"]
        period = p["rsi_period"]
        if n < period:
            st["rsi_gain_sum"] = st["rsi_gain_sum"] + gain
            st["rsi_loss_sum"] = st["rsi_loss_sum"] + loss
        elif n == period:
            st["rsi_gain_sum"] = st["rsi_gain_sum"] + gain
            st["rsi_loss_sum"] = st["rsi_loss_sum"] + loss
            st["rsi_avg_gain"] = st["rsi_gain_sum"] / period
            st["rsi_avg_loss"] = st["rsi_loss_sum"] / period
        else:
            st["rsi_avg_gain"] = (st["rsi_avg_gain"] * (period - 1) + gain) / period
            st["rsi_avg_loss"] = (st["rsi_avg_loss"] * (period - 1) + loss) / period
        if st["rsi_avg_loss"] == 0.0:
            st["rsi"] = 100.0 if st["rsi_avg_gain"] > 0.0 else 50.0
        else:
            rs = st["rsi_avg_gain"] / st["rsi_avg_loss"]
            st["rsi"] = 100.0 - 100.0 / (1.0 + rs)
        tr = max(h - l, abs(h - st["prev_close"]), abs(l - st["prev_close"]))
        atr_period = p["atr_period"]
        if n < atr_period:
            st["atr_sum"] = st["atr_sum"] + tr
            st["atr"] = st["atr_sum"] / n if n > 0 else tr
        elif n == atr_period:
            st["atr_sum"] = st["atr_sum"] + tr
            st["atr"] = st["atr_sum"] / atr_period
        else:
            st["atr"] = (st["atr"] * (atr_period - 1) + tr) / atr_period
        st["cross_up"] = st["ema_fast"] > st["ema_slow"] and st["prev_fast"] <= st["prev_slow"]
        st["cross_down"] = st["ema_fast"] < st["ema_slow"] and st["prev_fast"] >= st["prev_slow"]
        st["prev_fast"] = st["ema_fast"]
        st["prev_slow"] = st["ema_slow"]
        st["rsi_prev"] = c
        st["prev_close"] = c
        st["bars_seen"] = n + 1

    def on_bar(self, ctx):
        self._update(ctx)
        st = ctx["state"]
        p = self.p
        closes = ctx["closes"]
        highs = ctx["highs"]
        lows = ctx["lows"]
        st["ema_slow"] = st["ema_exit"]
        if ctx.get("in_position", False):
            return None
        if st["bars_seen"] < max(p["lookback"], p["ema_exit"]) + 2:
            return None
        lookback = p["lookback"]
        hh = max(highs[-(lookback + 1):-1])
        ll = min(lows[-(lookback + 1):-1])
        c = closes[-1]
        rsi = st["rsi"]
        atr = st["atr"]
        if atr <= 0.0:
            return None
        if c > hh and rsi < p["rsi_buy"]:
            return {
                "direction": "long",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "breakout_long",
            }
        if c < ll and rsi > p["rsi_sell"]:
            return {
                "direction": "short",
                "stop_distance": atr * p["atr_stop"],
                "take_profit_distance": atr * p["take_profit_atr"],
                "rationale_code": "breakout_short",
            }
        return None

    def on_position(self, ctx):
        st = ctx["state"]
        p = self.p
        side = ctx["side"]
        closes = ctx["closes"]
        if ctx["bars_held"] >= p["max_bars"]:
            return {"action": "exit", "reason": "time"}
        if side == "long" and closes[-1] < st["ema_exit"]:
            return {"action": "exit", "reason": "signal"}
        if side == "short" and closes[-1] > st["ema_exit"]:
            return {"action": "exit", "reason": "signal"}
        return None

    def manifest(self):
        return dict(MANIFEST)

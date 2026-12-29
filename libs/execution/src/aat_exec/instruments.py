"""Instrument specifications: contract size, lot step, min/max qty, tick size,
capabilities per venue.

Used for lot conversion (lots -> units) and capability gating. Each broker/venue
can override specs; defaults are provided for common forex/gold/crypto symbols.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class InstrumentSpec:
    instrument_id: str
    symbol: str
    broker_symbol: str
    venue: str
    asset_class: str  # forex | gold | crypto | equity
    base_currency: str
    quote_currency: str
    settlement_currency: str
    contract_type: str  # spot | linear | inverse
    contract_size: Decimal
    lot_step: Decimal
    min_quantity: Decimal
    max_quantity: Decimal
    tick_size: Decimal
    price_precision: int
    quantity_precision: int
    min_notional: Decimal
    margin_requirement: Decimal
    trading_hours: str
    capabilities: frozenset[str] = field(default_factory=frozenset)
    tradable: bool = True


DEFAULT_SPECS: dict[str, InstrumentSpec] = {}


def _spec(
    symbol: str,
    broker_symbol: str,
    venue: str,
    asset_class: str,
    base: str,
    quote: str,
    settlement: str,
    contract_type: str,
    contract_size: str,
    lot_step: str = "0.01",
    min_qty: str = "0.01",
    max_qty: str = "100",
    tick: str = "0.00001",
    price_prec: int = 5,
    qty_prec: int = 2,
    min_notional: str = "0",
    margin: str = "0.02",
    hours: str = "24/5",
    caps: tuple[str, ...] = ("market", "limit", "stop"),
    tradable: bool = True,
) -> InstrumentSpec:
    return InstrumentSpec(
        instrument_id=f"{venue}:{symbol}",
        symbol=symbol,
        broker_symbol=broker_symbol,
        venue=venue,
        asset_class=asset_class,
        base_currency=base,
        quote_currency=quote,
        settlement_currency=settlement,
        contract_type=contract_type,
        contract_size=Decimal(contract_size),
        lot_step=Decimal(lot_step),
        min_quantity=Decimal(min_qty),
        max_quantity=Decimal(max_qty),
        tick_size=Decimal(tick),
        price_precision=price_prec,
        quantity_precision=qty_prec,
        min_notional=Decimal(min_notional),
        margin_requirement=Decimal(margin),
        trading_hours=hours,
        capabilities=frozenset(caps),
        tradable=tradable,
    )


# Forex standard: 1 lot = 100,000 units
_FOREX_CONTRACT = "100000"
_FOREX_CAPS = ("market", "limit", "stop", "stop_market", "reduce_only")

for _sym, _base, _quote in [
    ("EUR-USD", "EUR", "USD"),
    ("GBP-USD", "GBP", "USD"),
    ("USD-JPY", "USD", "JPY"),
    ("AUD-USD", "AUD", "USD"),
    ("USD-CHF", "USD", "CHF"),
]:
    DEFAULT_SPECS[f"oanda-demo:{_sym}"] = _spec(
        _sym,
        _sym.replace("-", "_"),
        "oanda-demo",
        "forex",
        _base,
        _quote,
        _quote,
        "spot",
        _FOREX_CONTRACT,
        tick="0.00001",
        caps=_FOREX_CAPS,
    )
    # JPY pairs tick 0.001
    if "JPY" in _sym:
        DEFAULT_SPECS[f"oanda-demo:{_sym}"] = _spec(
            _sym,
            _sym.replace("-", "_"),
            "oanda-demo",
            "forex",
            _base,
            _quote,
            _quote,
            "spot",
            _FOREX_CONTRACT,
            tick="0.001",
            price_prec=3,
            caps=_FOREX_CAPS,
        )

# Gold (Forexer MT5): broker metadata was imported from the user's Forexer
# account. Contract size=100 oz, volume min/step=0.01 lots, tick=0.01.
# The imported commission is unknown and the cost/spec records are unverified.
# Keep execution disabled until the MT5 execution adapter and risk/cost gates
# are independently validated.
DEFAULT_SPECS["forexer:XAU-USD"] = _spec(
    "XAU-USD",
    "XAUUSD",
    "forexer",
    "gold",
    "XAU",
    "USD",
    "USD",
    "spot",
    "100",
    lot_step="0.01",
    min_qty="0.01",
    max_qty="50",
    tick="0.01",
    price_prec=2,
    qty_prec=2,
    margin="0",
    caps=(),
    tradable=False,
)

# Crypto (Bybit testnet): 1 unit = 1 contract typically
_CRYPTO_CAPS = ("market", "limit", "stop", "stop_market", "stop_limit", "reduce_only")
for _sym in ["BTC-USD", "ETH-USD"]:
    _base = _sym.split("-")[0]
    # Spot: quote = settlement = USD
    DEFAULT_SPECS[f"bybit-testnet:{_sym}:spot"] = _spec(
        _sym,
        _sym.replace("-", ""),
        "bybit-testnet",
        "crypto",
        _base,
        "USD",
        "USD",
        "spot",
        "1",
        lot_step="0.001",
        min_qty="0.001",
        tick="0.01",
        price_prec=2,
        qty_prec=3,
        caps=_CRYPTO_CAPS,
    )
    # Linear (USDT-margined): quote USDT, settlement USDT
    DEFAULT_SPECS[f"bybit-testnet:{_sym}:linear"] = _spec(
        _sym,
        f"{_base}USDT",
        "bybit-testnet",
        "crypto",
        _base,
        "USDT",
        "USDT",
        "linear",
        "1",
        lot_step="0.001",
        min_qty="0.001",
        tick="0.01",
        price_prec=2,
        qty_prec=3,
        caps=_CRYPTO_CAPS,
    )
    # Inverse (coin-margined): quote USD, settlement base coin
    DEFAULT_SPECS[f"bybit-testnet:{_sym}:inverse"] = _spec(
        _sym,
        f"{_base}USD",
        "bybit-testnet",
        "crypto",
        _base,
        "USD",
        _base,
        "inverse",
        "1",
        lot_step="1",
        min_qty="1",
        tick="0.5",
        price_prec=1,
        qty_prec=0,
        caps=_CRYPTO_CAPS,
    )

# Backward-compatible alias: plain symbol resolves to spot.
for _sym in ["BTC-USD", "ETH-USD"]:
    if f"bybit-testnet:{_sym}:spot" in DEFAULT_SPECS:
        DEFAULT_SPECS[f"bybit-testnet:{_sym}"] = DEFAULT_SPECS[f"bybit-testnet:{_sym}:spot"]


class InstrumentRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, InstrumentSpec] = dict(DEFAULT_SPECS)

    def get(self, venue: str, symbol: str, contract_type: str | None = None) -> InstrumentSpec | None:
        if contract_type is not None:
            # An explicit product request is authoritative. Never substitute spot,
            # linear, or inverse when the requested contract is unavailable.
            return self._specs.get(f"{venue}:{symbol}:{contract_type}")
        spec = self._specs.get(f"{venue}:{symbol}")
        if spec is not None:
            return spec
        return self._specs.get(f"{venue}:{symbol}:spot")

    def register(self, spec: InstrumentSpec) -> None:
        # Validate before storing (fail-closed on bad specs).
        if not spec.venue.strip() or not spec.symbol.strip() or not spec.broker_symbol.strip():
            raise ValueError("venue, symbol, and broker_symbol are required")
        if spec.contract_type not in {"spot", "linear", "inverse"}:
            raise ValueError("unsupported contract_type")
        positive = {
            "contract_size": spec.contract_size,
            "lot_step": spec.lot_step,
            "min_quantity": spec.min_quantity,
            "max_quantity": spec.max_quantity,
            "tick_size": spec.tick_size,
        }
        for name, value in positive.items():
            if not value.is_finite() or value <= 0:
                raise ValueError(f"{name} must be positive and finite")
        if spec.max_quantity < spec.min_quantity:
            raise ValueError("max_quantity must be greater than or equal to min_quantity")
        if not spec.min_notional.is_finite() or spec.min_notional < 0:
            raise ValueError("min_notional must be non-negative and finite")
        if not spec.margin_requirement.is_finite() or spec.margin_requirement < 0:
            raise ValueError("margin_requirement must be non-negative and finite")
        if spec.price_precision < 0 or spec.quantity_precision < 0:
            raise ValueError("precision values must be non-negative")
        if not spec.tradable and spec.capabilities:
            raise ValueError("non-tradable instruments cannot advertise execution capabilities")
        qualified_key = f"{spec.venue}:{spec.symbol}:{spec.contract_type}"
        plain_key = f"{spec.venue}:{spec.symbol}"
        self._specs[qualified_key] = spec
        # Plain-symbol lookup is a compatibility alias for spot only. Registering
        # another contract type must never overwrite that alias.
        if spec.contract_type == "spot":
            self._specs[plain_key] = spec

    def all_specs(self) -> list[InstrumentSpec]:
        # Exclude plain-symbol compatibility aliases from the inventory.
        return [
            spec
            for key, spec in self._specs.items()
            if key == f"{spec.venue}:{spec.symbol}:{spec.contract_type}"
        ]

    def has_capability(self, venue: str, symbol: str, capability: str) -> bool:
        spec = self.get(venue, symbol)
        if spec is None:
            return False
        return capability in spec.capabilities


def lots_to_units(lots: Decimal, contract_size: Decimal) -> Decimal:
    """Convert lots to units: units = lots * contract_size."""
    return (lots * contract_size).quantize(Decimal("0.00000001"))


def units_to_lots(units: Decimal, contract_size: Decimal) -> Decimal:
    if contract_size <= 0:
        return Decimal("0")
    return (units / contract_size).quantize(Decimal("0.00000001"))


def validate_quantity(spec: InstrumentSpec, qty: Decimal) -> str | None:
    """Return error code or None if valid."""
    if qty <= 0:
        return "INVALID_QUANTITY_NONPOSITIVE"
    if qty != qty:  # NaN check
        return "INVALID_QUANTITY_NAN"
    try:
        if not qty.is_finite():
            return "INVALID_QUANTITY_NONFINITE"
    except Exception:
        return "INVALID_QUANTITY_NONFINITE"
    if qty < spec.min_quantity:
        return "BELOW_MIN_QUANTITY"
    if qty > spec.max_quantity:
        return "ABOVE_MAX_QUANTITY"
    # step check
    if spec.lot_step > 0:
        remainder = (qty / spec.lot_step) % 1
        if remainder != 0:
            return "INVALID_LOT_STEP"
    # min notional
    if spec.min_notional > 0 and qty * spec.contract_size < spec.min_notional:
        return "BELOW_MIN_NOTIONAL"
    return None


GLOBAL_REGISTRY = InstrumentRegistry()

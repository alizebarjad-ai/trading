"""Mandatory cost model for backtests (docs/07 §4, docs/08 §3)."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


class CostModelError(ValueError):
    """Raised when no valid cost model is supplied; backtest must fail."""


@dataclass(frozen=True)
class CostModel:
    venue: str
    asset_class: str
    spread_bps: float
    commission_bps: float
    slippage_base_bps: float
    slippage_k_sqrt: float
    funding_bps_per_day: float = 0.0
    swap_bps_per_day: float = 0.0
    latency_bars: int = 0
    reference_participation: float = 0.01
    # Instrument / broker specification (Phase 2 of integrated backtest plan).
    contract_size: float = 1.0
    lot_step: float = 0.01
    min_volume: float = 0.0
    max_volume: float = 0.0  # 0.0 means unlimited
    base_currency: str = ""
    quote_currency: str = ""
    account_currency: str = ""

    def __post_init__(self) -> None:
        numeric = (
            self.spread_bps,
            self.commission_bps,
            self.slippage_base_bps,
            self.slippage_k_sqrt,
            self.funding_bps_per_day,
            self.swap_bps_per_day,
            self.reference_participation,
            self.contract_size,
            self.lot_step,
            self.min_volume,
            self.max_volume,
        )
        if not all(math.isfinite(float(value)) for value in numeric):
            raise CostModelError("cost model values must be finite")
        if min(self.spread_bps, self.commission_bps, self.slippage_base_bps, self.slippage_k_sqrt) < 0:
            raise CostModelError("spread, commission and slippage costs cannot be negative")
        if self.reference_participation < 0 or self.latency_bars < 0:
            raise CostModelError("participation and latency must be non-negative")
        if self.contract_size <= 0 or self.lot_step <= 0:
            raise CostModelError("contract_size and lot_step must be positive")
        if self.asset_class.strip().lower() in {"forex", "gold"} and self.contract_size <= 1.0:
            raise CostModelError(
                "forex and gold require an explicit broker contract_size greater than 1.0; "
                "the unit-size fallback is invalid"
            )
        if self.min_volume < 0 or self.max_volume < 0:
            raise CostModelError("volume limits must be non-negative")
        if self.max_volume > 0 and self.max_volume < self.min_volume:
            raise CostModelError("max_volume must be >= min_volume")
        if self.funding_bps_per_day != 0 and self.swap_bps_per_day != 0:
            raise CostModelError("configure either funding_bps_per_day or swap_bps_per_day, not both")

    @property
    def daily_financing_bps(self) -> float:
        """Daily financing charge; negative swap values represent credits."""
        return self.swap_bps_per_day if self.swap_bps_per_day != 0 else self.funding_bps_per_day

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def one_way_bps(self, *, volume_participation: float | None = None) -> float:
        participation = (
            self.reference_participation if volume_participation is None else max(volume_participation, 0.0)
        )
        slippage = self.slippage_base_bps + self.slippage_k_sqrt * math.sqrt(participation)
        return self.spread_bps / 2.0 + self.commission_bps + slippage

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CostModel:
        required = (
            "venue",
            "asset_class",
            "spread_bps",
            "commission_bps",
            "slippage_base_bps",
            "slippage_k_sqrt",
        )
        missing = [key for key in required if key not in data]
        if missing:
            raise CostModelError(f"cost model missing fields: {missing}")
        return cls(
            venue=str(data["venue"]),
            asset_class=str(data["asset_class"]),
            spread_bps=float(data["spread_bps"]),
            commission_bps=float(data["commission_bps"]),
            slippage_base_bps=float(data["slippage_base_bps"]),
            slippage_k_sqrt=float(data["slippage_k_sqrt"]),
            funding_bps_per_day=float(data.get("funding_bps_per_day", 0.0)),
            swap_bps_per_day=float(data.get("swap_bps_per_day", 0.0)),
            latency_bars=int(data.get("latency_bars", 0)),
            reference_participation=float(data.get("reference_participation", 0.01)),
            contract_size=float(data.get("contract_size", 1.0)),
            lot_step=float(data.get("lot_step", 0.01)),
            min_volume=float(data.get("min_volume", 0.0)),
            max_volume=float(data.get("max_volume", 0.0)),
            base_currency=str(data.get("base_currency", "")),
            quote_currency=str(data.get("quote_currency", "")),
            account_currency=str(data.get("account_currency", "")),
        )


def cost_models_dir() -> Path:
    return Path(__file__).resolve().parent / "cost_models"


def load_cost_model(asset_class: str, venue: str | None = None) -> CostModel:
    """Load a cost model from `cost_models/<asset_class>.json`.

    Missing file or missing fields is a hard error: a backtest never runs without
    an explicit cost model.
    """
    path = cost_models_dir() / f"{asset_class}.json"
    if not path.exists():
        raise CostModelError(f"no cost model for asset_class={asset_class} (expected {path.name})")
    data = json.loads(path.read_text(encoding="utf-8"))
    model = CostModel.from_dict(data)
    if venue is not None and model.venue != venue:
        raise CostModelError(f"cost model venue {model.venue!r} does not match {venue!r}")
    return model


def stress_cost_model(
    model: CostModel, *, spread_mult: float = 1.0, extra_slippage_bps: float = 0.0
) -> CostModel:
    return CostModel(
        venue=model.venue,
        asset_class=model.asset_class,
        spread_bps=model.spread_bps * spread_mult,
        commission_bps=model.commission_bps,
        slippage_base_bps=model.slippage_base_bps + extra_slippage_bps,
        slippage_k_sqrt=model.slippage_k_sqrt,
        funding_bps_per_day=model.funding_bps_per_day,
        swap_bps_per_day=model.swap_bps_per_day,
        latency_bars=model.latency_bars,
        reference_participation=model.reference_participation,
        contract_size=model.contract_size,
        lot_step=model.lot_step,
        min_volume=model.min_volume,
        max_volume=model.max_volume,
        base_currency=model.base_currency,
        quote_currency=model.quote_currency,
        account_currency=model.account_currency,
    )


def resolve_instrument_cost_model(
    models: dict[tuple[str, str], CostModel],
    *,
    venue: str,
    symbol: str,
) -> CostModel:
    """Resolve an explicitly configured (venue, symbol) cost model.

    There is deliberately no asset-class or cross-venue fallback: a generic Yahoo
    model must never silently become a Forexer execution-cost model.
    """
    normalized_venue = venue.strip().lower()
    normalized_symbol = symbol.strip().upper()
    if not normalized_venue or not normalized_symbol:
        raise CostModelError("venue and symbol are required for instrument cost resolution")
    matches: list[CostModel] = []
    for key, candidate in models.items():
        if not isinstance(key, tuple) or len(key) != 2:
            raise CostModelError(f"invalid cost model key: {key!r}")
        key_venue, key_symbol = key
        if (
            str(key_venue).strip().lower() == normalized_venue
            and str(key_symbol).strip().upper() == normalized_symbol
        ):
            matches.append(candidate)

    if not matches:
        raise CostModelError(
            f"no explicit cost model configured for venue={normalized_venue!r}, symbol={normalized_symbol!r}"
        )
    if len(matches) > 1:
        raise CostModelError(
            f"multiple cost models resolve to venue={normalized_venue!r}, symbol={normalized_symbol!r}"
        )

    model = matches[0]
    if model.venue.strip().lower() != normalized_venue:
        raise CostModelError("resolved cost model venue does not match requested venue")
    return model

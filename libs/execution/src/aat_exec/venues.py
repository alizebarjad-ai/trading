"""Real (sandbox/paper) broker adapters (docs/05, docs/08).

These adapters touch the network and require credentials; tests using them are
marked ``@pytest.mark.venue`` and are skipped in CI. Each adapter implements
``aat_exec.adapter.BrokerAdapter`` and never retries a failed submit.
"""

from __future__ import annotations

import json as _json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from aat_exec.adapter import (
    OrderRequest,
    VenueAck,
    VenueAPIError,
    VenueFill,
    VenueOrderView,
    VenuePositionView,
    VenueTimeout,
)
from aat_exec.instruments import (
    GLOBAL_REGISTRY,
    lots_to_units,
    units_to_lots,
    validate_quantity,
)
from aat_exec.paper import PaperBrokerAdapter


class _BaseHttpAdapter:
    venue: str = ""

    def __init__(self, *, timeout_s: float = 10.0) -> None:
        self._timeout = timeout_s

    def _base_url(self) -> str:
        raise NotImplementedError

    def _request(
        self, method: str, path: str, *, headers: dict[str, str] | None = None, body: Any = None
    ) -> tuple[int, Any]:
        url = self._base_url().rstrip("/") + path
        data = None
        if body is not None:
            if isinstance(body, str):
                data = body.encode("utf-8")
            elif isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = _json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        if data is not None and "Content-Type" not in (headers or {}):
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read()
                try:
                    parsed = _json.loads(raw) if raw else {}
                except Exception:
                    parsed = {}
                return resp.status, parsed
        except urllib.error.HTTPError as exc:
            try:
                parsed = _json.loads(exc.read() or b"{}")
            except Exception:
                parsed = {}
            return exc.code, parsed
        except (urllib.error.URLError, TimeoutError) as exc:
            raise VenueTimeout(str(exc)) from exc

    def connected(self) -> bool:
        try:
            status, _ = self._request("GET", "/")
            return status < 500
        except VenueTimeout:
            return False
        except Exception:
            return False


class AlpacaPaperAdapter(_BaseHttpAdapter):
    venue = "alpaca-paper"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str = "https://paper-api.alpaca.markets",
        timeout_s: float = 10.0,
    ) -> None:
        super().__init__(timeout_s=timeout_s)
        self._api_key = api_key or os.environ.get("ALPACA_API_KEY", "")
        self._api_secret = api_secret or os.environ.get("ALPACA_API_SECRET", "")
        self._base = base_url

    def _base_url(self) -> str:
        return self._base

    def _headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self._api_key,
            "APCA-API-SECRET-KEY": self._api_secret,
        }

    def connected(self) -> bool:
        try:
            status, _ = self._request("GET", "/v2/account", headers=self._headers())
        except VenueTimeout:
            return False
        return 200 <= status < 300

    def submit(self, request: OrderRequest, *, now: datetime) -> VenueAck:
        body: dict[str, Any] = {
            "client_order_id": request.client_order_id,
            "symbol": request.symbol,
            "qty": str(request.quantity),
            "side": request.side,
            "type": request.order_type,
            "time_in_force": request.time_in_force.lower(),
        }
        if request.limit_price is not None:
            body["limit_price"] = str(request.limit_price)
        if request.stop_price is not None:
            body["stop_price"] = str(request.stop_price)
        if request.reduce_only:
            body["reduce_only"] = True
        status, data = self._request("POST", "/v2/orders", headers=self._headers(), body=body)
        if status >= 500:
            raise VenueAPIError(f"oanda submit outcome unknown HTTP {status}: {data}")
        if status >= 500:
            raise VenueAPIError(f"oanda submit outcome unknown HTTP {status}: {data}")
        if status >= 400:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code=f"HTTP_{status}")
        state = _alpaca_state(str(data.get("status", "accepted")))
        fill = None
        if state in {"FILLED", "PARTIALLY_FILLED"} and data.get("filled_qty"):
            fill = VenueFill(
                venue_fill_id=str(data.get("id", request.client_order_id)),
                quantity=Decimal(str(data.get("filled_qty", "0"))),
                price=Decimal(str(data.get("filled_avg_price") or request.reference_price or "0")),
            )
        return VenueAck(venue_order_id=str(data.get("id", "")), state=state, fill=fill)

    def cancel(self, client_order_id: str, *, now: datetime, venue_order_id: str | None = None) -> bool:
        del now
        oid = venue_order_id or client_order_id
        status, _ = self._request("DELETE", f"/v2/orders/{oid}", headers=self._headers())
        return status in (200, 204)

    def get_order(self, client_order_id: str, *, now: datetime | None = None) -> VenueOrderView | None:
        del now
        status, data = self._request("GET", "/v2/orders?status=all&limit=100", headers=self._headers())
        if status >= 400 or not isinstance(data, list):
            if status >= 400:
                raise VenueAPIError(f"alpaca get_order HTTP {status}")
            return None
        for o in data:
            if str(o.get("client_order_id", "")) != client_order_id:
                continue
            return VenueOrderView(
                client_order_id=str(o.get("client_order_id", "")),
                venue_order_id=str(o.get("id", "")),
                state=_alpaca_state(str(o.get("status", "accepted"))),
                quantity=Decimal(str(o.get("qty", "0"))),
                filled_quantity=Decimal(str(o.get("filled_qty", "0"))),
                avg_filled_price=Decimal(str(o.get("filled_avg_price")))
                if o.get("filled_avg_price")
                else None,
                symbol=str(o.get("symbol", "")),
                order_type=str(o.get("type", "market")),
                reduce_only=bool(o.get("reduce_only", False)),
            )
        return None

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]:
        status, data = self._request("GET", "/v2/orders?status=open", headers=self._headers())
        if status >= 400:
            raise VenueAPIError(f"alpaca open_orders HTTP {status}")
        if not isinstance(data, list):
            return ()
        out = []
        for o in data:
            out.append(
                VenueOrderView(
                    client_order_id=str(o.get("client_order_id", "")),
                    venue_order_id=str(o.get("id", "")),
                    state=_alpaca_state(str(o.get("status", "accepted"))),
                    quantity=Decimal(str(o.get("qty", "0"))),
                    filled_quantity=Decimal(str(o.get("filled_qty", "0"))),
                    avg_filled_price=Decimal(str(o.get("filled_avg_price")))
                    if o.get("filled_avg_price")
                    else None,
                    symbol=str(o.get("symbol", "")),
                    order_type=str(o.get("type", "market")),
                    reduce_only=bool(o.get("reduce_only", False)),
                )
            )
        return tuple(out)

    def positions(self, account_ref: str) -> tuple[VenuePositionView, ...]:
        status, data = self._request("GET", "/v2/positions", headers=self._headers())
        if status >= 400:
            raise VenueAPIError(f"alpaca positions HTTP {status}")
        if not isinstance(data, list):
            return ()
        out = []
        for p in data:
            qty = Decimal(str(p.get("qty", "0")))
            side = str(p.get("side", "long" if qty >= 0 else "short")).lower()
            out.append(
                VenuePositionView(
                    symbol=str(p.get("symbol", "")),
                    side="long"
                    if side.startswith("long") or (side not in {"short", "sell"} and qty >= 0)
                    else "short",
                    quantity=abs(qty),
                    avg_entry_price=Decimal(str(p.get("avg_entry_price", "0"))),
                )
            )
        return tuple(out)


def _alpaca_state(status: str) -> str:
    s = (status or "").lower()
    if s == "filled":
        return "FILLED"
    if s in {"partially_filled", "partiallyfilled"}:
        return "PARTIALLY_FILLED"
    if s in {"canceled", "expired", "rejected"}:
        return "REJECTED"
    return "ACKNOWLEDGED"


class OandaDemoAdapter(_BaseHttpAdapter):
    venue = "oanda-demo"

    def __init__(
        self,
        *,
        account_id: str | None = None,
        api_token: str | None = None,
        base_url: str = "https://api-fxpractice.oanda.com",
        timeout_s: float = 10.0,
    ) -> None:
        super().__init__(timeout_s=timeout_s)
        self._account_id = account_id or os.environ.get("OANDA_ACCOUNT_ID", "")
        self._token = api_token or os.environ.get("OANDA_API_TOKEN", "")
        self._base = base_url

    def _base_url(self) -> str:
        return self._base

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def connected(self) -> bool:
        if not self._account_id or not self._token:
            return False
        try:
            status, _ = self._request("GET", f"/v3/accounts/{self._account_id}", headers=self._headers())
        except VenueTimeout:
            return False
        return 200 <= status < 300

    def submit(self, request: OrderRequest, *, now: datetime) -> VenueAck:
        del now
        spec = GLOBAL_REGISTRY.get("oanda-demo", request.symbol)
        if spec is None:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="MISSING_INSTRUMENT")
        # Capability gating
        order_type = request.order_type.lower()
        if order_type not in spec.capabilities:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="UNSUPPORTED_ORDER_TYPE")
        if request.reduce_only and "reduce_only" not in spec.capabilities:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="UNSUPPORTED_REDUCE_ONLY")
        # Quantity validation
        err = validate_quantity(spec, request.quantity)
        if err is not None:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code=err)
        # Lot -> units conversion
        units = lots_to_units(request.quantity, spec.contract_size)
        if units <= 0:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="INVALID_QUANTITY")
        signed_units = units if request.side.lower() == "buy" else -units
        tif = request.time_in_force
        if order_type == "market" and tif == "GTC":
            tif = "IOC"
        if tif not in {"GTC", "GTD", "GFD", "FOK", "IOC"}:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="INVALID_TIME_IN_FORCE")
        oanda_order_types = {
            "market": "MARKET",
            "limit": "LIMIT",
            "stop": "STOP",
            "stop_market": "STOP",
        }
        venue_order_type = oanda_order_types.get(order_type)
        if venue_order_type is None:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="UNSUPPORTED_ORDER_TYPE")
        order_body: dict[str, Any] = {
            "type": venue_order_type,
            "instrument": spec.broker_symbol,
            "units": str(signed_units),
            "timeInForce": tif,
            "clientExtensions": {"id": request.client_order_id},
        }
        # A market-entry stop_price is a position stop, not an order trigger.
        # The engine submits the protective stop separately after the fill.
        if order_type == "limit":
            if request.limit_price is None:
                return VenueAck(venue_order_id="", state="REJECTED", reject_code="MISSING_LIMIT_PRICE")
            order_body["price"] = str(request.limit_price)
        elif order_type in {"stop", "stop_market"}:
            if request.stop_price is None:
                return VenueAck(venue_order_id="", state="REJECTED", reject_code="MISSING_STOP_PRICE")
            order_body["price"] = str(request.stop_price)
        # OANDA reduce-only via positionFill (close existing position)
        if request.reduce_only:
            order_body["positionFill"] = "REDUCE_ONLY"
            order_body.pop("reduceOnly", None)
        body = {"order": order_body}
        status, data = self._request(
            "POST", f"/v3/accounts/{self._account_id}/orders", headers=self._headers(), body=body
        )
        if status >= 500:
            raise VenueAPIError(f"oanda submit outcome unknown HTTP {status}: {data}")
        if status >= 400:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code=f"HTTP_{status}")
        fill_tx = data.get("orderFillTransaction")
        create_tx = data.get("orderCreateTransaction")
        if not fill_tx and not create_tx:
            raise VenueAPIError(
                "oanda submit response contains neither orderFillTransaction nor orderCreateTransaction"
            )
        venue_order_id = str((create_tx or {}).get("id") or (fill_tx or {}).get("orderID") or "")
        if not venue_order_id:
            raise VenueAPIError("oanda submit response does not contain a recoverable venue order ID")

        fill = None
        state = "ACKNOWLEDGED"
        if fill_tx:
            try:
                units_filled = abs(Decimal(str(fill_tx["units"])))
                fill_price = Decimal(str(fill_tx["price"]))
                fee = Decimal(str(fill_tx.get("commission", "0") or "0"))
                fill_time = datetime.fromisoformat(str(fill_tx["time"]).replace("Z", "+00:00"))
                fill_id = str(fill_tx["id"])
            except (KeyError, ArithmeticError, TypeError, ValueError) as exc:
                # The POST may have succeeded. Never downgrade an unparseable
                # execution response to a clean rejection.
                raise VenueAPIError("oanda submit returned incomplete fill details") from exc
            fill_quantity = units_to_lots(units_filled, spec.contract_size)
            if (
                not units_filled.is_finite()
                or units_filled <= 0
                or not fill_quantity.is_finite()
                or fill_quantity <= 0
                or fill_quantity > request.quantity
                or not fill_price.is_finite()
                or fill_price <= 0
                or not fee.is_finite()
                or fee < 0
                or fill_time.tzinfo is None
                or not fill_id
            ):
                raise VenueAPIError("oanda submit returned invalid fill details")

            account_status, account_data = self._request(
                "GET", f"/v3/accounts/{self._account_id}", headers=self._headers()
            )
            if account_status >= 400:
                raise VenueAPIError(f"oanda account currency lookup HTTP {account_status}")
            account = account_data.get("account", {}) if isinstance(account_data, dict) else {}
            fee_currency = str(account.get("currency", "")).strip()
            if not fee_currency:
                raise VenueAPIError("oanda account response did not include account currency")

            fill = VenueFill(
                venue_fill_id=fill_id,
                quantity=fill_quantity,
                price=fill_price,
                fee=fee,
                fee_currency=fee_currency,
                filled_at=fill_time.astimezone(UTC),
                fee_reported="commission" in fill_tx and fill_tx.get("commission") is not None,
            )
            state = "FILLED" if fill_quantity == request.quantity else "PARTIALLY_FILLED"

        return VenueAck(venue_order_id=venue_order_id, state=state, fill=fill)

    def cancel(
        self,
        client_order_id: str,
        *,
        now: datetime,
        venue_order_id: str | None = None,
    ) -> bool:
        del now
        oid = venue_order_id or client_order_id
        status, _ = self._request(
            "PUT", f"/v3/accounts/{self._account_id}/orders/{oid}/cancel", headers=self._headers()
        )
        return status in (200, 204)

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]:
        status, data = self._request(
            "GET", f"/v3/accounts/{self._account_id}/pendingOrders", headers=self._headers()
        )
        if status >= 400:
            raise VenueAPIError(f"oanda open_orders HTTP {status}")
        out = []
        for o in data.get("orders") or []:
            sym = str(o.get("instrument", "")).replace("_", "-")
            spec = GLOBAL_REGISTRY.get("oanda-demo", sym)
            if spec is None:
                raise VenueAPIError(f"oanda response contains unregistered instrument: {sym}")
            cs = spec.contract_size
            units = Decimal(str(o.get("units", "0")).lstrip("-") or "0")
            out.append(
                VenueOrderView(
                    client_order_id=str(o.get("clientExtensions", {}).get("id", o.get("id", ""))),
                    venue_order_id=str(o.get("id", "")),
                    state="ACKNOWLEDGED",
                    quantity=units_to_lots(units, cs),
                    filled_quantity=Decimal("0"),
                    symbol=sym,
                    order_type=str(o.get("type", "market")).lower(),
                    reduce_only=bool(o.get("reduceOnly", False)),
                )
            )
        return tuple(out)

    def _order_record(self, client_order_id: str) -> dict[str, Any] | None:
        if not self._account_id or not self._token:
            return None
        order_specifier = urllib.parse.quote(f"@{client_order_id}", safe="@")
        status, data = self._request(
            "GET",
            f"/v3/accounts/{self._account_id}/orders/{order_specifier}",
            headers=self._headers(),
        )
        if status == 404:
            return None
        if status >= 400:
            raise VenueAPIError(f"oanda get_order HTTP {status}")
        order = data.get("order") if isinstance(data, dict) else None
        if not isinstance(order, dict):
            raise VenueAPIError("oanda get_order response did not contain an order")
        returned_client_id = str(order.get("clientExtensions", {}).get("id", ""))
        if returned_client_id != client_order_id:
            raise VenueAPIError("oanda get_order returned a different client order id")
        if not str(order.get("id", "")).strip():
            raise VenueAPIError("oanda get_order response did not contain an order id")
        return order

    def _order_fill_transactions(self, order: dict[str, Any]) -> tuple[dict[str, Any], ...]:
        order_id = str(order["id"])
        state = str(order.get("state", "")).upper()
        terminal_transaction_id = order.get("fillingTransactionID") or order.get("cancellingTransactionID")
        if terminal_transaction_id is None:
            if state in {"FILLED", "CANCELLED"}:
                raise VenueAPIError(
                    f"oanda {state.lower()} order {order_id} is missing its terminal transaction id"
                )
            return ()
        try:
            if int(str(terminal_transaction_id)) < int(order_id):
                raise ValueError("transaction range is reversed")
        except ValueError as exc:
            raise VenueAPIError(f"oanda order {order_id} has invalid transaction identifiers") from exc
        query = (
            f"from={urllib.parse.quote(order_id, safe='')}"
            f"&to={urllib.parse.quote(str(terminal_transaction_id), safe='')}"
        )
        status, data = self._request(
            "GET",
            f"/v3/accounts/{self._account_id}/transactions/idrange?{query}",
            headers=self._headers(),
        )
        if status >= 400:
            raise VenueAPIError(f"oanda order transaction lookup HTTP {status}")
        transactions = data.get("transactions") if isinstance(data, dict) else None
        if not isinstance(transactions, list):
            raise VenueAPIError(f"oanda transaction range for order {order_id} is malformed")
        return tuple(
            tx
            for tx in transactions
            if isinstance(tx, dict)
            and tx.get("type") == "ORDER_FILL"
            and str(tx.get("orderID", "")) == order_id
        )

    def get_order(self, client_order_id: str, *, now: datetime | None = None) -> VenueOrderView | None:
        del now
        order = self._order_record(client_order_id)
        if order is None:
            return None
        symbol = str(order.get("instrument", "")).replace("_", "-")
        spec = GLOBAL_REGISTRY.get("oanda-demo", symbol)
        if spec is None:
            raise VenueAPIError(f"oanda response contains unregistered instrument: {symbol}")
        try:
            requested_units = abs(Decimal(str(order["units"])))
            if not requested_units.is_finite() or requested_units <= 0:
                raise ValueError("invalid requested units")
            quantity = units_to_lots(requested_units, spec.contract_size)
        except (KeyError, ArithmeticError, ValueError) as exc:
            raise VenueAPIError(f"oanda order {order['id']} has invalid quantity") from exc

        transactions = self._order_fill_transactions(order)
        filled_units = Decimal("0")
        weighted_value = Decimal("0")
        for tx in transactions:
            try:
                units = abs(Decimal(str(tx["units"])))
                price = Decimal(str(tx["price"]))
            except (KeyError, ArithmeticError, ValueError) as exc:
                raise VenueAPIError(f"oanda order {order['id']} has incomplete fill details") from exc
            if not units.is_finite() or units <= 0 or not price.is_finite() or price <= 0:
                raise VenueAPIError(f"oanda order {order['id']} has invalid fill details")
            filled_units += units
            weighted_value += units * price

        filled_quantity = units_to_lots(filled_units, spec.contract_size)
        average_price = weighted_value / filled_units if filled_units > 0 else None
        venue_state = str(order.get("state", "")).upper()
        if venue_state == "FILLED":
            state = "FILLED" if filled_quantity >= quantity else "PARTIALLY_FILLED"
        elif venue_state == "CANCELLED":
            state = "CANCELED"
        elif venue_state in {"PENDING", "TRIGGERED"}:
            state = "PARTIALLY_FILLED" if filled_quantity > 0 else "ACKNOWLEDGED"
        else:
            raise VenueAPIError(f"oanda order {order['id']} has unsupported state {venue_state!r}")

        return VenueOrderView(
            client_order_id=client_order_id,
            venue_order_id=str(order["id"]),
            state=state,
            quantity=quantity,
            filled_quantity=filled_quantity,
            symbol=symbol,
            order_type=str(order.get("type", "market")).lower(),
            reduce_only=str(order.get("positionFill", "")).upper() == "REDUCE_ONLY",
            avg_filled_price=average_price,
        )

    def executions(self, client_order_id: str) -> tuple[VenueFill, ...]:
        """Return individual ORDER_FILL transactions for the exact OANDA client order."""
        order = self._order_record(client_order_id)
        if order is None:
            return ()
        symbol = str(order.get("instrument", "")).replace("_", "-")
        spec = GLOBAL_REGISTRY.get("oanda-demo", symbol)
        if spec is None:
            raise VenueAPIError(f"oanda execution history contains unregistered instrument: {symbol}")
        transactions = self._order_fill_transactions(order)
        if not transactions:
            return ()

        account_status, account_data = self._request(
            "GET", f"/v3/accounts/{self._account_id}", headers=self._headers()
        )
        if account_status >= 400:
            raise VenueAPIError(f"oanda account currency lookup HTTP {account_status}")
        account = account_data.get("account", {}) if isinstance(account_data, dict) else {}
        fee_currency = str(account.get("currency", "")).strip()
        if not fee_currency:
            raise VenueAPIError("oanda account response did not include account currency")

        fills: list[VenueFill] = []
        for tx in transactions:
            try:
                units = abs(Decimal(str(tx["units"])))
                price = Decimal(str(tx["price"]))
                fee = Decimal(str(tx.get("commission", "0") or "0"))
                timestamp = datetime.fromisoformat(str(tx["time"]).replace("Z", "+00:00"))
                fill_id = str(tx["id"]).strip()
            except (KeyError, ArithmeticError, TypeError, ValueError) as exc:
                raise VenueAPIError(f"oanda order {order['id']} has incomplete execution details") from exc
            if (
                not fill_id
                or not units.is_finite()
                or units <= 0
                or not price.is_finite()
                or price <= 0
                or not fee.is_finite()
                or fee < 0
                or timestamp.tzinfo is None
            ):
                raise VenueAPIError(f"oanda order {order['id']} has invalid execution details")
            fills.append(
                VenueFill(
                    venue_fill_id=fill_id,
                    quantity=units_to_lots(units, spec.contract_size),
                    price=price,
                    fee=fee,
                    fee_currency=fee_currency,
                    filled_at=timestamp.astimezone(UTC),
                    fee_reported="commission" in tx and tx.get("commission") is not None,
                )
            )
        return tuple(
            sorted(
                fills,
                key=lambda fill: (
                    fill.filled_at or datetime.min.replace(tzinfo=UTC),
                    fill.venue_fill_id,
                ),
            )
        )

    def positions(self, account_ref: str) -> tuple[VenuePositionView, ...]:
        status, data = self._request(
            "GET", f"/v3/accounts/{self._account_id}/positions", headers=self._headers()
        )
        if status >= 400:
            raise VenueAPIError(f"oanda positions HTTP {status}")
        out = []
        for p in data.get("positions") or []:
            long_units = Decimal(str(p.get("long", {}).get("units", "0")))
            short_units = Decimal(str(p.get("short", {}).get("units", "0")))
            sym = str(p.get("instrument", "")).replace("_", "-")
            spec = GLOBAL_REGISTRY.get("oanda-demo", sym)
            if spec is None:
                raise VenueAPIError(f"oanda response contains unregistered instrument: {sym}")
            cs = spec.contract_size
            if long_units != 0:
                out.append(
                    VenuePositionView(
                        symbol=sym,
                        side="long",
                        quantity=abs(units_to_lots(long_units, cs)),
                        avg_entry_price=Decimal(str(p.get("long", {}).get("averagePrice", "0"))),
                    )
                )
            if short_units != 0:
                out.append(
                    VenuePositionView(
                        symbol=sym,
                        side="short",
                        quantity=abs(units_to_lots(short_units, cs)),
                        avg_entry_price=Decimal(str(p.get("short", {}).get("averagePrice", "0"))),
                    )
                )
        return tuple(out)


class KrakenPaperAdapter(PaperBrokerAdapter):
    """Pure in-memory paper adapter for Kraken Spot.

    Never touches the network. Kraken Spot has no testnet/sandbox for order
    placement and does not support reduce-only or short selling; those
    capabilities are therefore NOT advertised.
    """

    venue: str = "kraken-paper"


class BybitTestnetAdapter(_BaseHttpAdapter):
    """Bybit V5 adapter. Defaults to TESTNET; live requires explicit opt-in.

    Live and testnet base URLs are strictly separated. Live cannot be enabled
    via environment variables or user settings; only an explicit constructor
    argument ``live=True`` (intended for controlled production use) enables it.
    """

    venue = "bybit-testnet"

    _TESTNET_URL = "https://api-testnet.bybit.com"
    _LIVE_URL = "https://api.bybit.com"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        live: bool = False,
        timeout_s: float = 10.0,
    ) -> None:
        super().__init__(timeout_s=timeout_s)
        self._api_key = api_key or os.environ.get("BYBIT_API_KEY", "")
        self._api_secret = api_secret or os.environ.get("BYBIT_API_SECRET", "")
        # Live opt-in is explicit only; env vars cannot flip paper->live.
        self._live = bool(live)
        self._base = self._LIVE_URL if self._live else self._TESTNET_URL
        self._order_symbols: dict[str, str] = {}

    def _base_url(self) -> str:
        return self._base

    @property
    def is_live(self) -> bool:
        return self._live

    def _sign(self, payload: str) -> dict[str, str]:
        import hashlib as _h
        import hmac as _m
        import time as _t

        ts = str(int(_t.time() * 1000))
        recv = "5000"
        sig = _m.new(
            self._api_secret.encode(), (ts + self._api_key + recv + payload).encode(), _h.sha256
        ).hexdigest()
        return {
            "X-BAPI-API-KEY": self._api_key,
            "X-BAPI-TIMESTAMP": ts,
            "X-BAPI-RECV-WINDOW": recv,
            "X-BAPI-SIGN": sig,
        }

    def connected(self) -> bool:
        if not self._api_key or not self._api_secret:
            return False
        try:
            # Use an authenticated private endpoint. Public market time does not
            # prove that credentials are valid or that this account is reachable.
            status, data = self._request("GET", "/v5/account/info", headers=self._sign(""))
        except VenueTimeout:
            return False
        return status < 400 and isinstance(data, dict) and data.get("retCode", 0) == 0

    def submit(self, request: OrderRequest, *, now: datetime) -> VenueAck:
        del now
        if not self._api_key or not self._api_secret:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="MISSING_CREDENTIALS")
        # The execution service currently has no contract_type field in its
        # instrument row. Until that is modeled end-to-end, this adapter is
        # deliberately linear-only; never resolve the plain-symbol spot alias.
        spec = GLOBAL_REGISTRY.get("bybit-testnet", request.symbol, contract_type="linear")
        if spec is None:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="MISSING_LINEAR_INSTRUMENT")
        order_type = request.order_type.lower()
        if order_type not in spec.capabilities:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="UNSUPPORTED_ORDER_TYPE")
        if request.reduce_only and "reduce_only" not in spec.capabilities:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="UNSUPPORTED_REDUCE_ONLY")
        err = validate_quantity(spec, request.quantity)
        if err is not None:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code=err)
        category = "linear"
        is_stop = order_type in {"stop", "stop_market", "stop_limit"}
        ot = "Market" if order_type in {"market", "stop", "stop_market"} else "Limit"
        body: dict[str, Any] = {
            "category": category,
            "symbol": spec.broker_symbol,
            "side": "Buy" if request.side.lower() == "buy" else "Sell",
            "orderType": ot,
            "qty": str(request.quantity),
            "orderLinkId": request.client_order_id,
        }
        if ot == "Limit":
            price = request.limit_price if request.limit_price is not None else request.stop_price
            if price is not None:
                body["price"] = str(price)
            body["timeInForce"] = request.time_in_force or "GTC"
        if is_stop:
            trigger = request.stop_price if request.stop_price is not None else request.limit_price
            if trigger is not None:
                body["triggerPrice"] = str(trigger)
            body["triggerDirection"] = 1 if request.side.lower() == "buy" else 2
            body["triggerBy"] = "LastPrice"
        if request.reduce_only:
            body["reduceOnly"] = True
        body_str = _json.dumps(body, separators=(",", ":"))
        headers = self._sign(body_str)
        status, data = self._request("POST", "/v5/order/create", headers=headers, body=body_str)
        if status >= 400:
            raise VenueAPIError(f"bybit submit HTTP {status}: {data}")
        if isinstance(data, dict) and data.get("retCode", 0) != 0:
            raise VenueAPIError(f"bybit submit error: {data.get('retMsg')}")
        result = data.get("result", {}) if isinstance(data, dict) else {}
        oid = str(result.get("orderId", request.client_order_id))
        if not oid or oid == "None":
            oid = request.client_order_id
        # Persist canonical symbol in the in-memory cache; API payloads use
        # broker_symbol from the explicit linear InstrumentSpec.
        self._order_symbols[request.client_order_id] = request.symbol
        self._order_symbols[oid] = request.symbol
        # persist client_order_id mapping via orderLinkId
        return VenueAck(
            venue_order_id=oid,
            state="ACKNOWLEDGED",
            detail={"orderLinkId": request.client_order_id, "category": category},
        )

    def _category_for(self, symbol: str) -> str:
        spec = GLOBAL_REGISTRY.get("bybit-testnet", symbol, contract_type="linear")
        if spec is None:
            raise VenueAPIError(f"bybit linear instrument is not registered: {symbol}")
        return "linear"

    def cancel(
        self,
        client_order_id: str,
        *,
        now: datetime,
        venue_order_id: str | None = None,
    ) -> bool:
        oid = venue_order_id or client_order_id
        symbol = self._order_symbols.get(oid) or self._order_symbols.get(client_order_id)
        if symbol is None:
            # The in-memory map is lost on restart. Recover the symbol from the
            # venue using the stable client order id before attempting cancel.
            existing = self.get_order(client_order_id, now=now)
            if existing is None:
                return False
            symbol = existing.symbol
            oid = existing.venue_order_id
        spec = GLOBAL_REGISTRY.get("bybit-testnet", symbol, contract_type="linear")
        if spec is None:
            raise VenueAPIError(f"bybit cancel cannot resolve linear instrument for {symbol}")
        category = self._category_for(symbol)
        body = {"category": category, "symbol": spec.broker_symbol, "orderId": oid}
        body_str = _json.dumps(body, separators=(",", ":"))
        headers = self._sign(body_str)
        status, data = self._request("POST", "/v5/order/cancel", headers=headers, body=body_str)
        if status >= 400:
            raise VenueAPIError(f"bybit cancel HTTP {status}: {data}")
        return bool(isinstance(data, dict) and data.get("retCode", 0) == 0)

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]:
        del account_ref
        out: list[VenueOrderView] = []
        for category in ("linear",):
            cursor = ""
            while True:
                query = f"category={category}"
                if cursor:
                    query += f"&cursor={cursor}"
                headers = self._sign(query)
                status, data = self._request("GET", f"/v5/order/realtime?{query}", headers=headers)
                if status >= 400:
                    raise VenueAPIError(f"bybit open_orders HTTP {status}: {data}")
                if isinstance(data, dict) and data.get("retCode", 0) != 0:
                    raise VenueAPIError(f"bybit open_orders error: {data.get('retMsg')}")
                result = data.get("result", {}) if isinstance(data, dict) else {}
                for o in result.get("list", []) or []:
                    view = self._bybit_view(o, str(o.get("orderLinkId") or ""))
                    if view is not None:
                        out.append(view)
                cursor = str(result.get("nextPageCursor", "") or "")
                if not cursor:
                    break
        return tuple(out)

    def get_order(self, client_order_id: str, *, now: datetime | None = None) -> VenueOrderView | None:
        del now
        # The execution path is explicitly linear-only until contract type is
        # represented in the persisted instrument and order contracts.
        category = "linear"
        query = f"category={category}&orderLinkId={client_order_id}"
        headers = self._sign(query)
        status, data = self._request("GET", f"/v5/order/realtime?{query}", headers=headers)
        if status >= 400:
            raise VenueAPIError(f"bybit get_order realtime HTTP {status}: {data}")
        if not isinstance(data, dict) or data.get("retCode", 0) != 0:
            detail = data.get("retMsg") if isinstance(data, dict) else data
            raise VenueAPIError(f"bybit get_order realtime error: {detail}")
        result = data.get("result", {}) or {}
        for o in result.get("list", []) or []:
            view = self._bybit_view(o, client_order_id)
            if view is not None:
                return view

        # Fall back to order history with pagination. API errors are not "not found".
        cursor = ""
        while True:
            q = f"category={category}&orderLinkId={client_order_id}"
            if cursor:
                q += f"&cursor={cursor}"
            headers = self._sign(q)
            status, data = self._request("GET", f"/v5/order/history?{q}", headers=headers)
            if status >= 400:
                raise VenueAPIError(f"bybit get_order history HTTP {status}: {data}")
            if not isinstance(data, dict) or data.get("retCode", 0) != 0:
                detail = data.get("retMsg") if isinstance(data, dict) else data
                raise VenueAPIError(f"bybit get_order history error: {detail}")
            result = data.get("result", {}) or {}
            for o in result.get("list", []) or []:
                view = self._bybit_view(o, client_order_id)
                if view is not None:
                    return view
            cursor = str(result.get("nextPageCursor", "") or "")
            if not cursor:
                break
        return None

    def executions(self, client_order_id: str) -> tuple[VenueFill, ...]:
        """Return every authoritative Bybit execution for a stable orderLinkId."""
        order = self.get_order(client_order_id)
        if order is None:
            return ()
        query_base = f"category=linear&orderId={urllib.parse.quote(order.venue_order_id, safe='')}"
        cursor = ""
        executions: list[VenueFill] = []
        seen: set[str] = set()
        while True:
            query = f"{query_base}&limit=100"
            if cursor:
                query += f"&cursor={urllib.parse.quote(cursor, safe='')}"
            headers = self._sign(query)
            status, data = self._request("GET", f"/v5/execution/list?{query}", headers=headers)
            if status >= 400:
                raise VenueAPIError(f"bybit executions HTTP {status}: {data}")
            if not isinstance(data, dict) or data.get("retCode", 0) != 0:
                detail = data.get("retMsg") if isinstance(data, dict) else data
                raise VenueAPIError(f"bybit executions error: {detail}")
            result = data.get("result", {}) or {}
            for item in result.get("list", []) or []:
                fill_id = str(item.get("execId", "")).strip()
                if not fill_id or fill_id in seen:
                    continue
                try:
                    quantity = Decimal(str(item["execQty"]))
                    price = Decimal(str(item["execPrice"]))
                    fee = Decimal(str(item.get("execFee", "0") or "0"))
                    timestamp_ms = int(str(item["execTime"]))
                except (KeyError, ArithmeticError, TypeError, ValueError) as exc:
                    raise VenueAPIError(
                        f"bybit execution history has incomplete fields for order {order.venue_order_id}"
                    ) from exc
                if (
                    not quantity.is_finite()
                    or quantity <= 0
                    or not price.is_finite()
                    or price <= 0
                    or not fee.is_finite()
                    or fee < 0
                    or timestamp_ms <= 0
                ):
                    raise VenueAPIError(
                        f"bybit execution history has invalid values for order {order.venue_order_id}"
                    )
                seen.add(fill_id)
                executions.append(
                    VenueFill(
                        venue_fill_id=fill_id,
                        quantity=quantity,
                        price=price,
                        fee=fee,
                        fee_currency=str(item.get("feeCurrency") or "USDT"),
                        filled_at=datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC),
                        fee_reported="execFee" in item and item.get("execFee") is not None,
                    )
                )
            cursor = str(result.get("nextPageCursor", "") or "")
            if not cursor:
                break
        return tuple(
            sorted(
                executions,
                key=lambda fill: (fill.filled_at or datetime.min.replace(tzinfo=UTC), fill.venue_fill_id),
            )
        )

    @staticmethod
    def _canonical_linear_symbol(broker_symbol: str) -> str:
        spec = next(
            (
                item
                for item in GLOBAL_REGISTRY.all_specs()
                if item.venue == "bybit-testnet"
                and item.contract_type == "linear"
                and item.broker_symbol == broker_symbol
            ),
            None,
        )
        if spec is None:
            raise VenueAPIError(f"bybit response contains unknown linear symbol: {broker_symbol}")
        return spec.symbol

    def _bybit_view(self, o: dict[str, Any], client_order_id: str) -> VenueOrderView | None:
        oid = str(o.get("orderId", ""))
        if not oid:
            return None
        cid = str(o.get("orderLinkId") or "")
        if client_order_id and cid != client_order_id:
            return None
        qty = Decimal(str(o.get("qty", "0")))
        filled = Decimal(str(o.get("cumExecQty", "0")))
        avg = _dec_or_none(o.get("avgPrice"))
        broker_symbol = str(o.get("symbol", ""))
        canonical_symbol = self._canonical_linear_symbol(broker_symbol)
        return VenueOrderView(
            client_order_id=cid,
            venue_order_id=oid,
            state=_bybit_state(str(o.get("orderStatus", "New"))),
            quantity=qty,
            filled_quantity=filled,
            symbol=canonical_symbol,
            order_type=str(o.get("orderType", "market")).lower(),
            reduce_only=bool(o.get("reduceOnly", False)),
            avg_filled_price=avg,
        )

    def positions(self, account_ref: str) -> tuple[VenuePositionView, ...]:
        del account_ref
        query = "category=linear"
        headers = self._sign(query)
        status, data = self._request("GET", f"/v5/position/list?{query}", headers=headers)
        if status >= 400:
            raise VenueAPIError(f"bybit positions HTTP {status}: {data}")
        if isinstance(data, dict) and data.get("retCode", 0) != 0:
            raise VenueAPIError(f"bybit positions error: {data.get('retMsg')}")
        result = data.get("result", {}) if isinstance(data, dict) else {}
        out: list[VenuePositionView] = []
        for p in result.get("list", []) or []:
            size = Decimal(str(p.get("size", "0")))
            if size == 0:
                continue
            out.append(
                VenuePositionView(
                    symbol=self._canonical_linear_symbol(str(p.get("symbol", ""))),
                    side="long" if str(p.get("side", "")).lower() == "buy" else "short",
                    quantity=size,
                    avg_entry_price=Decimal(str(p.get("avgPrice", "0"))),
                )
            )
        return tuple(out)


def _bybit_state(status: str) -> str:
    s = status.strip().lower().replace(" ", "").replace("_", "")
    if s == "filled":
        return "FILLED"
    if s == "partiallyfilled":
        return "PARTIALLY_FILLED"
    if s in {"partiallyfilledcanceled", "cancelled", "canceled"}:
        return "CANCELED"
    if s in {"rejected", "deactivated"}:
        return "REJECTED"
    return "ACKNOWLEDGED"


def _dec_or_none(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None

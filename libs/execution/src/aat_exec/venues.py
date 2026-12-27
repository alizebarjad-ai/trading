"""Real (sandbox/paper) broker adapters (docs/05, docs/08).

These adapters touch the network and require credentials; tests using them are
marked ``@pytest.mark.venue`` and are skipped in CI. Each adapter implements
``aat_exec.adapter.BrokerAdapter`` and never retries a failed submit.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json as _json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from decimal import Decimal
from pathlib import Path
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

    def cancel(self, client_order_id: str, *, now: datetime) -> bool:
        status, _ = self._request("DELETE", f"/v2/orders/{client_order_id}", headers=self._headers())
        return status in (200, 204, 404)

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
        units = request.quantity if request.side.lower() == "buy" else -request.quantity
        order_body: dict[str, Any] = {
            "type": "MARKET" if request.order_type == "market" else request.order_type.upper(),
            "instrument": request.symbol.replace("-", "_"),
            "units": str(units),
            "timeInForce": request.time_in_force,
            "clientExtensions": {"id": request.client_order_id},
        }
        if request.stop_price is not None:
            order_body["price"] = str(request.stop_price)
        if request.limit_price is not None:
            order_body["price"] = str(request.limit_price)
        if request.reduce_only:
            order_body["reduceOnly"] = True
        body = {"order": order_body}
        status, data = self._request(
            "POST", f"/v3/accounts/{self._account_id}/orders", headers=self._headers(), body=body
        )
        if status >= 400:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code=f"HTTP_{status}")
        order = data.get("orderFillTransaction") or data.get("orderCreateTransaction") or {}
        vo = str(order.get("id", request.client_order_id))
        state = "FILLED" if data.get("orderFillTransaction") else "ACKNOWLEDGED"
        fill = None
        if state == "FILLED":
            fill = VenueFill(
                venue_fill_id=str(order.get("id", request.client_order_id)),
                quantity=request.quantity,
                price=Decimal(str(order.get("price", request.reference_price or "0"))),
            )
        return VenueAck(venue_order_id=vo, state=state, fill=fill)

    def cancel(self, client_order_id: str, *, now: datetime) -> bool:
        status, _ = self._request(
            "PUT", f"/v3/accounts/{self._account_id}/orders/{client_order_id}/cancel", headers=self._headers()
        )
        return status in (200, 204, 404)

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]:
        status, data = self._request(
            "GET", f"/v3/accounts/{self._account_id}/pendingOrders", headers=self._headers()
        )
        if status >= 400:
            raise VenueAPIError(f"oanda open_orders HTTP {status}")
        out = []
        for o in data.get("orders") or []:
            out.append(
                VenueOrderView(
                    client_order_id=str(o.get("clientExtensions", {}).get("id", o.get("id", ""))),
                    venue_order_id=str(o.get("id", "")),
                    state="ACKNOWLEDGED",
                    quantity=Decimal(str(o.get("units", "0")).lstrip("-") or "0"),
                    filled_quantity=Decimal("0"),
                    symbol=str(o.get("instrument", "")).replace("_", "-"),
                    order_type=str(o.get("type", "market")).lower(),
                    reduce_only=bool(o.get("reduceOnly", False)),
                )
            )
        return tuple(out)

    def get_order(self, client_order_id: str, *, now: datetime | None = None) -> VenueOrderView | None:
        del now
        if not self._account_id or not self._token:
            return None
        status, data = self._request(
            "GET", f"/v3/accounts/{self._account_id}/pendingOrders", headers=self._headers()
        )
        if status >= 400:
            raise VenueAPIError(f"oanda get_order HTTP {status}")
        for o in data.get("orders") or []:
            cid = str(o.get("clientExtensions", {}).get("id", o.get("id", "")))
            if cid != client_order_id:
                continue
            return VenueOrderView(
                client_order_id=cid,
                venue_order_id=str(o.get("id", "")),
                state="ACKNOWLEDGED",
                quantity=Decimal(str(o.get("units", "0")).lstrip("-") or "0"),
                filled_quantity=Decimal("0"),
                symbol=str(o.get("instrument", "")).replace("_", "-"),
                order_type=str(o.get("type", "market")).lower(),
                reduce_only=bool(o.get("reduceOnly", False)),
            )
        # Fall back to transaction history for filled/canceled orders.
        status, data = self._request(
            "GET", f"/v3/accounts/{self._account_id}/transactions?count=100", headers=self._headers()
        )
        if status >= 400:
            raise VenueAPIError(f"oanda get_order HTTP {status}")
        transactions = data.get("transactions") or []
        create_tx = None
        for tx in transactions:
            if tx.get("type") != "ORDER_CREATE":
                continue
            if str(tx.get("clientExtensions", {}).get("id", "")) != client_order_id:
                continue
            create_tx = tx
            break
        if create_tx is None:
            return None
        venue_order_id = str(create_tx.get("orderID", create_tx.get("id", "")))
        quantity = Decimal(str(create_tx.get("units", "0")).lstrip("-") or "0")
        state = "ACKNOWLEDGED"
        filled_quantity = Decimal("0")
        avg_price: Decimal | None = None
        for tx in transactions:
            if str(tx.get("orderID", "")) != venue_order_id:
                continue
            if tx.get("type") == "ORDER_FILL":
                state = "FILLED"
                filled_quantity = quantity
                if tx.get("price") is not None:
                    avg_price = Decimal(str(tx.get("price")))
            elif tx.get("type") == "ORDER_CANCEL":
                state = "REJECTED"
        return VenueOrderView(
            client_order_id=client_order_id,
            venue_order_id=venue_order_id,
            state=state,
            quantity=quantity,
            filled_quantity=filled_quantity,
            avg_filled_price=avg_price,
            symbol=str(create_tx.get("instrument", "")).replace("_", "-"),
            order_type=str(create_tx.get("type", "market")).lower(),
            reduce_only=bool(create_tx.get("reduceOnly", False)),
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
            if long_units != 0:
                out.append(
                    VenuePositionView(
                        symbol=str(p.get("instrument", "")).replace("_", "-"),
                        side="long",
                        quantity=abs(long_units),
                        avg_entry_price=Decimal(str(p.get("long", {}).get("averagePrice", "0"))),
                    )
                )
            if short_units != 0:
                out.append(
                    VenuePositionView(
                        symbol=str(p.get("instrument", "")).replace("_", "-"),
                        side="short",
                        quantity=abs(short_units),
                        avg_entry_price=Decimal(str(p.get("short", {}).get("averagePrice", "0"))),
                    )
                )
        return tuple(out)


class KrakenPaperAdapter(_BaseHttpAdapter):
    venue = "kraken-paper"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str = "https://api.kraken.com",
        timeout_s: float = 10.0,
        state_path: str | Path | None = None,
    ) -> None:
        super().__init__(timeout_s=timeout_s)
        self._api_key = api_key or os.environ.get("KRAKEN_API_KEY", "")
        self._api_secret = api_secret or os.environ.get("KRAKEN_API_SECRET", "")
        self._base = base_url
        self._state_path = Path(state_path) if state_path is not None else None
        self._client_txids: dict[str, str] = {}
        self._load_state()

    def _load_state(self) -> None:
        if self._state_path is None or not self._state_path.exists():
            return
        try:
            data = _json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            self._client_txids = {str(k): str(v) for k, v in data.items()}

    def _persist_state(self) -> None:
        if self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(
                _json.dumps(self._client_txids, sort_keys=True), encoding="utf-8"
            )
        except OSError:
            return

    def _base_url(self) -> str:
        return self._base

    def _sign(self, path: str, postdata: str, nonce: str) -> str:
        message = path.encode("utf-8") + hashlib.sha256((nonce + postdata).encode("utf-8")).digest()
        mac = hmac.new(base64.b64decode(self._api_secret), message, hashlib.sha512)
        return base64.b64encode(mac.digest()).decode("utf-8")

    def _private_request(self, path: str, params: dict[str, Any] | None = None) -> tuple[int, Any]:
        if not self._api_key or not self._api_secret:
            return 401, {"error": ["MISSING_CREDENTIALS"]}
        data = dict(params or {})
        data.setdefault("nonce", str(int(time.time() * 1000)))
        postdata = urllib.parse.urlencode(data)
        headers = {
            "API-Key": self._api_key,
            "API-Sign": self._sign(path, postdata, str(data["nonce"])),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        url = self._base_url().rstrip("/") + path
        req = urllib.request.Request(url, data=postdata.encode("utf-8"), method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read()
                parsed = _json.loads(raw) if raw else {}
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
        if not self._api_key or not self._api_secret:
            return False
        status, data = self._private_request("/0/private/Balance")
        return status < 400 and not (isinstance(data, dict) and data.get("error"))

    def submit(self, request: OrderRequest, *, now: datetime) -> VenueAck:
        del now
        if not self._api_key or not self._api_secret:
            return VenueAck(venue_order_id="", state="REJECTED", reject_code="MISSING_CREDENTIALS")
        params: dict[str, Any] = {
            "pair": request.symbol.replace("-", ""),
            "type": request.side.lower(),
            "ordertype": "market" if request.order_type == "market" else request.order_type,
            "volume": str(request.quantity),
        }
        if request.limit_price is not None:
            params["price"] = str(request.limit_price)
        if request.stop_price is not None:
            params["price"] = str(request.stop_price)
        if request.reduce_only:
            params["reduce_only"] = True
        status, data = self._private_request("/0/private/AddOrder", params)
        if status >= 400 or (isinstance(data, dict) and data.get("error")):
            code = f"HTTP_{status}" if status >= 400 else str(data.get("error"))
            return VenueAck(venue_order_id="", state="REJECTED", reject_code=code)
        result = data.get("result", {}) if isinstance(data, dict) else {}
        txids = result.get("txid") or []
        venue_order_id = str(txids[0]) if txids else request.client_order_id
        self._client_txids[request.client_order_id] = venue_order_id
        self._persist_state()
        state = "ACKNOWLEDGED"
        descr = result.get("descr", {})
        if descr.get("order") and "filled" in str(descr.get("order", "")).lower():
            state = "FILLED"
        return VenueAck(venue_order_id=venue_order_id, state=state, fill=None)

    def cancel(self, client_order_id: str, *, now: datetime) -> bool:
        del now
        txid = self._client_txids.get(client_order_id, client_order_id)
        status, data = self._private_request("/0/private/CancelOrder", {"txid": txid})
        return not (status >= 400 or (isinstance(data, dict) and bool(data.get("error"))))

    def get_order(self, client_order_id: str, *, now: datetime | None = None) -> VenueOrderView | None:
        del now
        txid = self._client_txids.get(client_order_id)
        if txid is None:
            return None
        status, data = self._private_request("/0/private/QueryOrders", {"txid": txid, "trades": False})
        if status >= 400 or not isinstance(data, dict) or data.get("error"):
            if status >= 400:
                raise VenueAPIError(f"kraken get_order HTTP {status}")
            return None
        result = data.get("result", {})
        order = result.get(txid)
        if not order:
            return None
        descr = order.get("descr", {})
        status_text = str(order.get("status", "open")).lower()
        if status_text == "closed":
            state = "FILLED"
        elif status_text in {"canceled", "expired"}:
            state = "REJECTED"
        else:
            state = "ACKNOWLEDGED"
        vol = Decimal(str(order.get("vol", "0")))
        filled = Decimal(str(order.get("vol_exec", "0")))
        return VenueOrderView(
            client_order_id=client_order_id,
            venue_order_id=txid,
            state=state,
            quantity=vol,
            filled_quantity=filled,
            symbol=str(descr.get("pair", "")),
            order_type=str(descr.get("ordertype", "market")).lower(),
            reduce_only=False,
        )

    def open_orders(self, account_ref: str) -> tuple[VenueOrderView, ...]:
        del account_ref
        status, data = self._private_request("/0/private/OpenOrders", {})
        if status >= 400 or (isinstance(data, dict) and data.get("error")):
            if status >= 400:
                raise VenueAPIError(f"kraken open_orders HTTP {status}")
            return ()
        result = data.get("result", {}) if isinstance(data, dict) else {}
        open_orders = result.get("open", {}) or {}
        reverse = {v: k for k, v in self._client_txids.items()}
        out: list[VenueOrderView] = []
        for txid, order in open_orders.items():
            client_id = reverse.get(txid, txid)
            descr = order.get("descr", {})
            out.append(
                VenueOrderView(
                    client_order_id=client_id,
                    venue_order_id=txid,
                    state="ACKNOWLEDGED",
                    quantity=Decimal(str(order.get("vol", "0"))),
                    filled_quantity=Decimal(str(order.get("vol_exec", "0"))),
                    symbol=str(descr.get("pair", "")),
                    order_type=str(descr.get("ordertype", "market")).lower(),
                    reduce_only=False,
                )
            )
        return tuple(out)

    def positions(self, account_ref: str) -> tuple[VenuePositionView, ...]:
        del account_ref
        status, data = self._private_request("/0/private/OpenPositions", {})
        if status >= 400 or (isinstance(data, dict) and data.get("error")):
            if status >= 400:
                raise VenueAPIError(f"kraken positions HTTP {status}")
            return ()
        result = data.get("result", {}) if isinstance(data, dict) else {}
        out: list[VenuePositionView] = []
        for _pos_id, pos in (result or {}).items():
            vol = Decimal(str(pos.get("vol", "0")))
            side = "short" if str(pos.get("type", "")).lower().startswith("sell") else "long"
            cost = Decimal(str(pos.get("cost", "0")))
            vol_abs = abs(vol) if vol != 0 else Decimal("1")
            out.append(
                VenuePositionView(
                    symbol=str(pos.get("pair", "")),
                    side=side,
                    quantity=abs(vol),
                    avg_entry_price=cost / vol_abs if vol != 0 else Decimal("0"),
                )
            )
        return tuple(out)

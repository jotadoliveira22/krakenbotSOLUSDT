"""Cliente minimo para la REST API de Kraken (publica + privada)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
import urllib.parse
from typing import Any, Dict, List, Optional

import requests

log = logging.getLogger(__name__)

API_URL = "https://api.kraken.com"
PUBLIC_PATH = "/0/public/"
PRIVATE_PATH = "/0/private/"
DEFAULT_TIMEOUT = 20


class KrakenError(RuntimeError):
    pass


class KrakenClient:
    def __init__(self, api_key: str = "", api_secret: str = "") -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "krakenbot-solusdt/2.0"})

    # --------------------------------------------------------------- helpers
    def _public(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = API_URL + PUBLIC_PATH + method
        resp = self.session.get(url, params=params or {}, timeout=DEFAULT_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            raise KrakenError(f"{method}: {data['error']}")
        return data["result"]

    def _private(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not (self.api_key and self.api_secret):
            raise KrakenError("API key/secret requeridas para endpoints privados")
        path = PRIVATE_PATH + method
        url = API_URL + path
        body = dict(params or {})
        body["nonce"] = str(int(time.time() * 1000))
        post_data = urllib.parse.urlencode(body)
        message = path.encode() + hashlib.sha256((body["nonce"] + post_data).encode()).digest()
        signature = hmac.new(base64.b64decode(self.api_secret), message, hashlib.sha512)
        headers = {
            "API-Key": self.api_key,
            "API-Sign": base64.b64encode(signature.digest()).decode(),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        resp = self.session.post(url, data=post_data, headers=headers, timeout=DEFAULT_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            raise KrakenError(f"{method}: {data['error']}")
        return data["result"]

    # --------------------------------------------------------------- public
    def server_time(self) -> int:
        return int(self._public("Time")["unixtime"])

    def asset_pairs(self, pair: str) -> Dict[str, Any]:
        return self._public("AssetPairs", {"pair": pair})

    def ohlc(self, pair: str, interval: int, since: Optional[int] = None) -> List[List[float]]:
        params: Dict[str, Any] = {"pair": pair, "interval": interval}
        if since is not None:
            params["since"] = since
        result = self._public("OHLC", params)
        # primera clave es el nombre canonico del par; "last" es el ultimo timestamp
        for key, value in result.items():
            if key == "last":
                continue
            return value  # [time, open, high, low, close, vwap, volume, count]
        return []

    def ticker(self, pair: str) -> Dict[str, Any]:
        result = self._public("Ticker", {"pair": pair})
        for key, value in result.items():
            return value
        return {}

    # -------------------------------------------------------------- private
    def balance(self) -> Dict[str, float]:
        result = self._private("Balance")
        return {k: float(v) for k, v in result.items()}

    def open_orders(self) -> Dict[str, Any]:
        return self._private("OpenOrders").get("open", {})

    def add_order(
        self,
        pair: str,
        side: str,
        ordertype: str,
        volume: float,
        price: Optional[float] = None,
        price2: Optional[float] = None,
        validate: bool = False,
        userref: Optional[int] = None,
        reduce_only: bool = False,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "pair": pair,
            "type": side,                 # buy / sell
            "ordertype": ordertype,       # market / limit / stop-loss / take-profit
            "volume": f"{volume:.8f}",
        }
        if price is not None:
            params["price"] = f"{price:.4f}"
        if price2 is not None:
            params["price2"] = f"{price2:.4f}"
        if validate:
            params["validate"] = True
        if userref is not None:
            params["userref"] = userref
        if reduce_only:
            params["reduce_only"] = True
        return self._private("AddOrder", params)

    def cancel_order(self, txid: str) -> Dict[str, Any]:
        return self._private("CancelOrder", {"txid": txid})

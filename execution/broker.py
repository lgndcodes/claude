"""Broker abstraction — Alpaca and Tradier implementations."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

import requests

from config import CONFIG

logger = logging.getLogger(__name__)


@dataclass
class OrderResult:
    order_id: str = ""
    ticker: str = ""
    side: str = ""          # "buy" / "sell"
    qty: float = 0
    order_type: str = ""    # "market" / "limit"
    limit_price: Optional[float] = None
    filled_qty: float = 0
    filled_avg_price: float = 0.0
    status: str = ""        # "accepted" / "filled" / "partially_filled" / "rejected"
    submitted_at: datetime = field(default_factory=datetime.utcnow)
    error: str = ""

    @property
    def is_filled(self) -> bool:
        return self.status in ("filled", "partially_filled")


class BaseBroker(ABC):
    @abstractmethod
    def get_account(self) -> Dict:
        ...

    @abstractmethod
    def place_equity_order(
        self,
        ticker: str,
        side: str,
        qty: int,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        stop_price: Optional[float] = None,
    ) -> OrderResult:
        ...

    @abstractmethod
    def place_option_order(
        self,
        contract_symbol: str,
        side: str,
        contracts: int,
        order_type: str = "market",
        limit_price: Optional[float] = None,
    ) -> OrderResult:
        ...

    @abstractmethod
    def get_positions(self) -> List[Dict]:
        ...

    @abstractmethod
    def get_orders(self, status: str = "open") -> List[Dict]:
        ...

    @abstractmethod
    def cancel_order(self, order_id: str) -> bool:
        ...

    @abstractmethod
    def close_position(self, ticker: str) -> OrderResult:
        ...


# ──────────────────────────────────────────────────────────────────────── #
#  Alpaca Broker                                                             #
# ──────────────────────────────────────────────────────────────────────── #

class AlpacaBroker(BaseBroker):
    def __init__(self):
        from alpaca.trading.client import TradingClient
        from alpaca.trading.requests import (
            MarketOrderRequest, LimitOrderRequest, TrailingStopOrderRequest
        )
        from alpaca.trading.enums import OrderSide, TimeInForce

        self._cfg = CONFIG.broker
        paper = self._cfg.alpaca_paper
        self._client = TradingClient(
            api_key=self._cfg.alpaca_api_key,
            secret_key=self._cfg.alpaca_secret_key,
            paper=paper,
        )
        self._MarketOrderRequest = MarketOrderRequest
        self._LimitOrderRequest = LimitOrderRequest
        self._OrderSide = OrderSide
        self._TimeInForce = TimeInForce

    def get_account(self) -> Dict:
        try:
            acct = self._client.get_account()
            return {
                "equity": float(acct.equity),
                "buying_power": float(acct.buying_power),
                "cash": float(acct.cash),
                "portfolio_value": float(acct.portfolio_value),
                "daytrade_count": acct.daytrade_count,
            }
        except Exception as exc:
            logger.error("Alpaca get_account failed: %s", exc)
            return {}

    def place_equity_order(
        self,
        ticker: str,
        side: str,
        qty: int,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        stop_price: Optional[float] = None,
    ) -> OrderResult:
        try:
            side_enum = (
                self._OrderSide.BUY if side == "buy" else self._OrderSide.SELL
            )
            if order_type == "limit" and limit_price:
                req = self._LimitOrderRequest(
                    symbol=ticker,
                    qty=qty,
                    side=side_enum,
                    time_in_force=self._TimeInForce.DAY,
                    limit_price=limit_price,
                )
            else:
                req = self._MarketOrderRequest(
                    symbol=ticker,
                    qty=qty,
                    side=side_enum,
                    time_in_force=self._TimeInForce.DAY,
                )
            order = self._client.submit_order(req)
            return OrderResult(
                order_id=str(order.id),
                ticker=ticker,
                side=side,
                qty=qty,
                order_type=order_type,
                limit_price=limit_price,
                status=str(order.status),
                submitted_at=order.submitted_at or datetime.utcnow(),
            )
        except Exception as exc:
            logger.error("Alpaca place_equity_order failed %s: %s", ticker, exc)
            return OrderResult(ticker=ticker, side=side, qty=qty, status="rejected", error=str(exc))

    def place_option_order(
        self,
        contract_symbol: str,
        side: str,
        contracts: int,
        order_type: str = "market",
        limit_price: Optional[float] = None,
    ) -> OrderResult:
        # Alpaca supports options via the same order endpoint with symbol=OCC symbol
        return self.place_equity_order(
            ticker=contract_symbol,
            side=side,
            qty=contracts,
            order_type=order_type,
            limit_price=limit_price,
        )

    def get_positions(self) -> List[Dict]:
        try:
            positions = self._client.get_all_positions()
            return [
                {
                    "ticker": p.symbol,
                    "qty": float(p.qty),
                    "avg_entry": float(p.avg_entry_price),
                    "current_price": float(p.current_price or 0),
                    "unrealized_pnl": float(p.unrealized_pl or 0),
                    "market_value": float(p.market_value or 0),
                    "side": p.side,
                }
                for p in positions
            ]
        except Exception as exc:
            logger.error("Alpaca get_positions failed: %s", exc)
            return []

    def get_orders(self, status: str = "open") -> List[Dict]:
        try:
            from alpaca.trading.requests import GetOrdersRequest
            from alpaca.trading.enums import QueryOrderStatus
            q_status = QueryOrderStatus.OPEN if status == "open" else QueryOrderStatus.ALL
            orders = self._client.get_orders(GetOrdersRequest(status=q_status))
            return [
                {
                    "order_id": str(o.id),
                    "ticker": o.symbol,
                    "side": str(o.side),
                    "qty": float(o.qty or 0),
                    "filled_qty": float(o.filled_qty or 0),
                    "status": str(o.status),
                    "submitted_at": o.submitted_at,
                }
                for o in orders
            ]
        except Exception as exc:
            logger.error("Alpaca get_orders failed: %s", exc)
            return []

    def cancel_order(self, order_id: str) -> bool:
        try:
            self._client.cancel_order_by_id(order_id)
            return True
        except Exception as exc:
            logger.error("Alpaca cancel_order failed %s: %s", order_id, exc)
            return False

    def close_position(self, ticker: str) -> OrderResult:
        try:
            self._client.close_position(ticker)
            return OrderResult(ticker=ticker, side="sell", status="accepted")
        except Exception as exc:
            logger.error("Alpaca close_position failed %s: %s", ticker, exc)
            return OrderResult(ticker=ticker, status="rejected", error=str(exc))


# ──────────────────────────────────────────────────────────────────────── #
#  Tradier Broker                                                            #
# ──────────────────────────────────────────────────────────────────────── #

class TradierBroker(BaseBroker):
    def __init__(self):
        self._cfg = CONFIG.broker
        self._base = (
            "https://sandbox.tradier.com/v1"
            if self._cfg.tradier_sandbox
            else "https://api.tradier.com/v1"
        )
        self._headers = {
            "Authorization": f"Bearer {self._cfg.tradier_token}",
            "Accept": "application/json",
        }
        self._account_id = self._cfg.tradier_account_id

    def _post(self, path: str, data: Dict) -> Dict:
        r = requests.post(
            f"{self._base}{path}", headers=self._headers, data=data, timeout=15
        )
        r.raise_for_status()
        return r.json()

    def _get(self, path: str, params: Dict = None) -> Dict:
        r = requests.get(
            f"{self._base}{path}", headers=self._headers, params=params or {}, timeout=15
        )
        r.raise_for_status()
        return r.json()

    def get_account(self) -> Dict:
        try:
            data = self._get(f"/accounts/{self._account_id}/balances")
            bal = data.get("balances", {})
            return {
                "equity": bal.get("equity", 0),
                "cash": bal.get("cash", {}).get("cash_available", 0),
                "buying_power": bal.get("margin", {}).get("option_buying_power", 0),
                "portfolio_value": bal.get("total_equity", 0),
            }
        except Exception as exc:
            logger.error("Tradier get_account failed: %s", exc)
            return {}

    def place_equity_order(
        self,
        ticker: str,
        side: str,
        qty: int,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        stop_price: Optional[float] = None,
    ) -> OrderResult:
        try:
            payload = {
                "class": "equity",
                "symbol": ticker,
                "side": side,
                "quantity": qty,
                "type": order_type,
                "duration": "day",
            }
            if order_type == "limit" and limit_price:
                payload["price"] = limit_price
            if stop_price:
                payload["stop"] = stop_price

            data = self._post(
                f"/accounts/{self._account_id}/orders", payload
            )
            order = data.get("order", {})
            return OrderResult(
                order_id=str(order.get("id", "")),
                ticker=ticker,
                side=side,
                qty=qty,
                order_type=order_type,
                limit_price=limit_price,
                status=order.get("status", "pending"),
            )
        except Exception as exc:
            logger.error("Tradier place_equity_order failed %s: %s", ticker, exc)
            return OrderResult(ticker=ticker, side=side, qty=qty, status="rejected", error=str(exc))

    def place_option_order(
        self,
        contract_symbol: str,
        side: str,
        contracts: int,
        order_type: str = "market",
        limit_price: Optional[float] = None,
    ) -> OrderResult:
        try:
            payload = {
                "class": "option",
                "symbol": contract_symbol.split(str(contracts))[0] if contracts > 1 else contract_symbol[:6],
                "option_symbol": contract_symbol,
                "side": "buy_to_open" if side == "buy" else "sell_to_close",
                "quantity": contracts,
                "type": order_type,
                "duration": "day",
            }
            if order_type == "limit" and limit_price:
                payload["price"] = limit_price

            data = self._post(
                f"/accounts/{self._account_id}/orders", payload
            )
            order = data.get("order", {})
            return OrderResult(
                order_id=str(order.get("id", "")),
                ticker=contract_symbol,
                side=side,
                qty=contracts,
                order_type=order_type,
                limit_price=limit_price,
                status=order.get("status", "pending"),
            )
        except Exception as exc:
            logger.error("Tradier place_option_order failed %s: %s", contract_symbol, exc)
            return OrderResult(
                ticker=contract_symbol, side=side, qty=contracts,
                status="rejected", error=str(exc)
            )

    def get_positions(self) -> List[Dict]:
        try:
            data = self._get(f"/accounts/{self._account_id}/positions")
            positions = data.get("positions", {}).get("position", [])
            if isinstance(positions, dict):
                positions = [positions]
            return [
                {
                    "ticker": p.get("symbol"),
                    "qty": float(p.get("quantity", 0)),
                    "avg_entry": float(p.get("cost_basis", 0)) / max(float(p.get("quantity", 1)), 1),
                    "current_price": 0.0,
                    "unrealized_pnl": 0.0,
                    "market_value": float(p.get("cost_basis", 0)),
                }
                for p in positions
            ]
        except Exception as exc:
            logger.error("Tradier get_positions failed: %s", exc)
            return []

    def get_orders(self, status: str = "open") -> List[Dict]:
        try:
            data = self._get(f"/accounts/{self._account_id}/orders")
            orders = data.get("orders", {}).get("order", [])
            if isinstance(orders, dict):
                orders = [orders]
            if status == "open":
                orders = [o for o in orders if o.get("status") in ("open", "partially_filled")]
            return orders
        except Exception as exc:
            logger.error("Tradier get_orders failed: %s", exc)
            return []

    def cancel_order(self, order_id: str) -> bool:
        try:
            r = requests.delete(
                f"{self._base}/accounts/{self._account_id}/orders/{order_id}",
                headers=self._headers,
                timeout=10,
            )
            r.raise_for_status()
            return True
        except Exception as exc:
            logger.error("Tradier cancel_order failed %s: %s", order_id, exc)
            return False

    def close_position(self, ticker: str) -> OrderResult:
        positions = self.get_positions()
        for p in positions:
            if p["ticker"] == ticker:
                qty = int(abs(p["qty"]))
                side = "sell" if p["qty"] > 0 else "buy"
                return self.place_equity_order(ticker, side, qty)
        return OrderResult(ticker=ticker, status="rejected", error="position not found")


def create_broker() -> BaseBroker:
    provider = CONFIG.broker.provider.lower()
    if provider == "tradier":
        return TradierBroker()
    return AlpacaBroker()

"""Order manager — tracks open positions, stop-losses, partial fills."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from config import CONFIG
from execution.broker import BaseBroker, OrderResult
from strategies.base import TradeSignal

logger = logging.getLogger(__name__)


@dataclass
class ManagedPosition:
    signal: TradeSignal
    entry_order: OrderResult
    stop_order_id: Optional[str] = None
    target_order_id: Optional[str] = None
    filled_qty: float = 0
    filled_avg_price: float = 0.0
    current_price: float = 0.0
    status: str = "open"   # "open" / "closed" / "stopped"
    opened_at: datetime = field(default_factory=datetime.utcnow)
    closed_at: Optional[datetime] = None
    realized_pnl: float = 0.0

    @property
    def unrealized_pnl(self) -> float:
        if self.filled_qty == 0:
            return 0.0
        multiplier = 100 if self.signal.asset_type == "option" else 1
        if self.signal.direction in ("long", "call"):
            return (self.current_price - self.filled_avg_price) * self.filled_qty * multiplier
        return (self.filled_avg_price - self.current_price) * self.filled_qty * multiplier

    @property
    def ticker(self) -> str:
        return self.signal.ticker


class OrderManager:
    def __init__(self, broker: BaseBroker):
        self._broker = broker
        self._positions: Dict[str, ManagedPosition] = {}  # signal_id → position

    # ------------------------------------------------------------------ #
    #  Open a new trade                                                     #
    # ------------------------------------------------------------------ #

    def open_trade(self, signal: TradeSignal) -> Optional[ManagedPosition]:
        if signal.position_size <= 0:
            logger.warning("Signal %s has zero position size — skipped", signal.id)
            return None

        if signal.asset_type == "option" and signal.contract_symbol:
            order = self._broker.place_option_order(
                contract_symbol=signal.contract_symbol,
                side="buy",
                contracts=signal.contracts,
                order_type="market",
            )
        else:
            side = "buy" if signal.direction in ("long", "call") else "sell"
            order = self._broker.place_equity_order(
                ticker=signal.ticker,
                side=side,
                qty=signal.shares,
                order_type="market",
            )

        if order.status == "rejected":
            logger.error(
                "Order rejected for signal %s: %s", signal.id, order.error
            )
            return None

        pos = ManagedPosition(
            signal=signal,
            entry_order=order,
            filled_qty=order.filled_qty or signal.shares or signal.contracts,
            filled_avg_price=order.filled_avg_price or signal.entry_price,
        )
        self._positions[signal.id] = pos

        # Place stop-loss bracket immediately
        self._place_stop(pos)

        logger.info(
            "Opened %s %s %s @ %.2f | stop=%.2f | target=%.2f",
            signal.strategy,
            signal.direction,
            signal.ticker,
            signal.entry_price,
            signal.stop_price,
            signal.target_price,
        )
        return pos

    def _place_stop(self, pos: ManagedPosition):
        """Place a stop-loss order for an open position."""
        signal = pos.signal
        if signal.asset_type == "option":
            return  # Options stops tracked manually (market orders on price breach)

        stop_side = "sell" if signal.direction in ("long", "call") else "buy"
        qty = int(pos.filled_qty)
        try:
            order = self._broker.place_equity_order(
                ticker=signal.ticker,
                side=stop_side,
                qty=qty,
                order_type="limit",
                limit_price=signal.stop_price,
                stop_price=signal.stop_price,
            )
            pos.stop_order_id = order.order_id
        except Exception as exc:
            logger.error("Failed to place stop for %s: %s", signal.id, exc)

    # ------------------------------------------------------------------ #
    #  Sync positions from broker                                           #
    # ------------------------------------------------------------------ #

    def sync(self):
        """Refresh position prices from broker and check for fills/stops."""
        broker_positions = {p["ticker"]: p for p in self._broker.get_positions()}
        open_orders = {o["order_id"]: o for o in self._broker.get_orders("open")}

        for sig_id, pos in list(self._positions.items()):
            if pos.status != "open":
                continue

            bp = broker_positions.get(pos.ticker)
            if bp:
                pos.current_price = bp.get("current_price", pos.current_price)
                pos.filled_qty = abs(bp.get("qty", pos.filled_qty))
            else:
                # Position no longer in broker — it was closed
                pos.status = "closed"
                pos.closed_at = datetime.utcnow()
                logger.info("Position %s (%s) closed externally", sig_id, pos.ticker)
                continue

            self._check_manual_stop(pos)
            self._check_target(pos)

    def _check_manual_stop(self, pos: ManagedPosition):
        """Close position if price breached stop (for options or missed stops)."""
        signal = pos.signal
        if signal.asset_type == "equity":
            return  # handled by broker stop order

        price = pos.current_price
        if signal.direction == "call" and price <= signal.stop_price:
            logger.info("Stop hit for %s %s", signal.strategy, signal.ticker)
            self._close_position(pos, reason="stopped")
        elif signal.direction == "put" and price >= signal.stop_price:
            logger.info("Stop hit for %s %s", signal.strategy, signal.ticker)
            self._close_position(pos, reason="stopped")

    def _check_target(self, pos: ManagedPosition):
        signal = pos.signal
        price = pos.current_price
        if signal.direction in ("long", "call") and price >= signal.target_price:
            logger.info("Target reached for %s %s", signal.strategy, signal.ticker)
            self._close_position(pos, reason="target")
        elif signal.direction in ("short", "put") and price <= signal.target_price:
            logger.info("Target reached for %s %s", signal.strategy, signal.ticker)
            self._close_position(pos, reason="target")

    def _close_position(self, pos: ManagedPosition, reason: str = "manual"):
        if pos.status != "open":
            return
        order = self._broker.close_position(pos.ticker)
        if order.status not in ("rejected",):
            # Cancel outstanding stop if any
            if pos.stop_order_id:
                self._broker.cancel_order(pos.stop_order_id)
            pos.status = "closed" if reason == "target" else "stopped"
            pos.closed_at = datetime.utcnow()
            pos.realized_pnl = pos.unrealized_pnl
            logger.info(
                "Closed %s (%s) reason=%s pnl=%.2f",
                pos.ticker, pos.signal.id, reason, pos.realized_pnl
            )

    def close_all(self):
        for pos in self._positions.values():
            if pos.status == "open":
                self._close_position(pos, reason="eod")

    # ------------------------------------------------------------------ #
    #  Accessors                                                            #
    # ------------------------------------------------------------------ #

    @property
    def open_positions(self) -> List[ManagedPosition]:
        return [p for p in self._positions.values() if p.status == "open"]

    @property
    def closed_positions(self) -> List[ManagedPosition]:
        return [p for p in self._positions.values() if p.status != "open"]

    @property
    def total_unrealized_pnl(self) -> float:
        return sum(p.unrealized_pnl for p in self.open_positions)

    @property
    def total_realized_pnl(self) -> float:
        return sum(p.realized_pnl for p in self.closed_positions)

    def position_count(self) -> int:
        return len(self.open_positions)

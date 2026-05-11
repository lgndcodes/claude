"""Risk management — position sizing, daily loss limits, Kelly Criterion."""
from __future__ import annotations

import logging
import math
from datetime import date
from typing import Dict, List, Optional

from config import CONFIG
from strategies.base import TradeSignal

logger = logging.getLogger(__name__)


class RiskManager:
    def __init__(self):
        self._cfg = CONFIG.risk
        self._daily_pnl: float = 0.0
        self._daily_date: date = date.today()
        self._trade_wins: List[float] = []   # win amounts
        self._trade_losses: List[float] = [] # loss amounts (positive values)
        self._shutoff: bool = False

    # ------------------------------------------------------------------ #
    #  Daily reset                                                          #
    # ------------------------------------------------------------------ #

    def _check_date_reset(self):
        today = date.today()
        if today != self._daily_date:
            self._daily_pnl = 0.0
            self._daily_date = today
            self._shutoff = False
            logger.info("Daily P&L reset for %s", today)

    # ------------------------------------------------------------------ #
    #  Position sizing                                                      #
    # ------------------------------------------------------------------ #

    def size_position(
        self,
        signal: TradeSignal,
        account_value: float,
        win_rate: Optional[float] = None,
    ) -> TradeSignal:
        """Fill in position_size, shares/contracts, and risk_amount on the signal."""
        self._check_date_reset()

        if self._shutoff:
            signal.position_size = 0
            signal.notes += " | SHUTOFF: daily loss limit hit"
            return signal

        risk_dollars = account_value * (self._cfg.max_risk_per_trade_pct / 100.0)

        if self._cfg.position_sizing == "kelly" and win_rate is not None:
            risk_dollars = self._kelly_size(account_value, win_rate, signal.risk_reward)
        else:
            risk_dollars = self._fixed_fractional_size(account_value)

        # Clamp to available daily risk headroom
        remaining_daily_budget = (
            account_value * (self._cfg.max_daily_loss_pct / 100.0) + self._daily_pnl
        )
        risk_dollars = min(risk_dollars, max(remaining_daily_budget, 0))

        if risk_dollars <= 0:
            signal.position_size = 0
            return signal

        per_share_risk = abs(signal.entry_price - signal.stop_price)
        if per_share_risk <= 0:
            signal.position_size = 0
            return signal

        signal.risk_amount = round(risk_dollars, 2)

        if signal.asset_type == "option":
            # Options: 1 contract = 100 shares, cost = last_price × 100
            # Use risk_dollars as max premium outlay (defined risk trade)
            contract_cost = (signal.entry_price * 100) or 1
            contracts = max(1, int(risk_dollars / contract_cost))
            signal.contracts = contracts
            signal.position_size = round(contracts * contract_cost, 2)
        else:
            shares = math.floor(risk_dollars / per_share_risk)
            shares = max(1, shares)
            signal.shares = shares
            signal.position_size = round(shares * signal.entry_price, 2)

        return signal

    def _fixed_fractional_size(self, account_value: float) -> float:
        return account_value * (self._cfg.max_risk_per_trade_pct / 100.0)

    def _kelly_size(
        self,
        account_value: float,
        win_rate: float,
        risk_reward: float,
    ) -> float:
        """Full Kelly fraction, scaled by kelly_fraction to reduce variance."""
        if risk_reward <= 0 or win_rate <= 0:
            return self._fixed_fractional_size(account_value)
        b = risk_reward
        p = win_rate
        q = 1 - p
        kelly = (b * p - q) / b
        kelly = max(kelly, 0.0)
        kelly *= self._cfg.kelly_fraction
        return account_value * kelly

    # ------------------------------------------------------------------ #
    #  P&L tracking and limits                                             #
    # ------------------------------------------------------------------ #

    def record_trade_close(self, pnl: float):
        self._check_date_reset()
        self._daily_pnl += pnl
        if pnl > 0:
            self._trade_wins.append(pnl)
        else:
            self._trade_losses.append(abs(pnl))
        self._check_shutoff()

    def _check_shutoff(self):
        account = self._cfg.account_size
        loss_limit = account * (self._cfg.max_daily_loss_pct / 100.0)
        if self._daily_pnl <= -loss_limit:
            self._shutoff = True
            logger.warning(
                "DAILY LOSS LIMIT REACHED: P&L=%.2f, limit=%.2f — engine shutoff",
                self._daily_pnl,
                -loss_limit,
            )

    @property
    def is_shutoff(self) -> bool:
        self._check_date_reset()
        return self._shutoff

    @property
    def daily_pnl(self) -> float:
        self._check_date_reset()
        return self._daily_pnl

    # ------------------------------------------------------------------ #
    #  Statistics                                                           #
    # ------------------------------------------------------------------ #

    @property
    def win_rate(self) -> float:
        total = len(self._trade_wins) + len(self._trade_losses)
        if total == 0:
            return 0.0
        return len(self._trade_wins) / total

    @property
    def avg_win(self) -> float:
        return sum(self._trade_wins) / len(self._trade_wins) if self._trade_wins else 0.0

    @property
    def avg_loss(self) -> float:
        return sum(self._trade_losses) / len(self._trade_losses) if self._trade_losses else 0.0

    @property
    def profit_factor(self) -> float:
        total_wins = sum(self._trade_wins)
        total_losses = sum(self._trade_losses)
        return total_wins / total_losses if total_losses > 0 else float("inf")

    def stats_dict(self) -> Dict:
        return {
            "daily_pnl": round(self._daily_pnl, 2),
            "win_rate": round(self.win_rate, 3),
            "avg_win": round(self.avg_win, 2),
            "avg_loss": round(self.avg_loss, 2),
            "profit_factor": round(self.profit_factor, 2),
            "total_trades": len(self._trade_wins) + len(self._trade_losses),
            "wins": len(self._trade_wins),
            "losses": len(self._trade_losses),
            "shutoff": self._shutoff,
        }

    def validate_signal(self, signal: TradeSignal, account_value: float) -> bool:
        """Pre-trade sanity checks — returns False to reject the signal."""
        if self.is_shutoff:
            logger.warning("Signal %s rejected: engine is in shutoff", signal.id)
            return False
        if not signal.is_valid:
            return False
        if signal.risk_reward < self._cfg.min_risk_reward:
            logger.debug(
                "Signal %s rejected: R:R %.2f < min %.2f",
                signal.id,
                signal.risk_reward,
                self._cfg.min_risk_reward,
            )
            return False
        return True

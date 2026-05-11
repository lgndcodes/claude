"""Base strategy contract and shared signal types."""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

import pandas as pd


@dataclass
class TradeSignal:
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    ticker: str = ""
    strategy: str = ""
    direction: str = ""        # "call" / "put" (options) or "long" / "short" (equity)
    asset_type: str = "equity" # "equity" or "option"
    entry_price: float = 0.0
    target_price: float = 0.0
    stop_price: float = 0.0
    # Options-specific
    strike: Optional[float] = None
    expiry: Optional[str] = None
    option_type: Optional[str] = None  # "call" / "put"
    contract_symbol: Optional[str] = None
    # Sizing
    position_size: float = 0.0        # dollars
    shares: int = 0
    contracts: int = 0
    risk_amount: float = 0.0
    risk_reward: float = 0.0
    # Meta
    confidence: float = 0.5
    timestamp: datetime = field(default_factory=datetime.utcnow)
    notes: str = ""

    @property
    def is_valid(self) -> bool:
        return (
            self.ticker
            and self.entry_price > 0
            and self.target_price > 0
            and self.stop_price > 0
            and self.risk_reward >= 1.0
        )


class BaseStrategy(ABC):
    name: str = "base"

    @abstractmethod
    def generate_signals(self, ticker: str, df: pd.DataFrame) -> List[TradeSignal]:
        """Analyse data and return a list of TradeSignals (may be empty)."""
        ...

    def _risk_reward(self, entry: float, target: float, stop: float) -> float:
        reward = abs(target - entry)
        risk = abs(entry - stop)
        if risk == 0:
            return 0.0
        return round(reward / risk, 2)

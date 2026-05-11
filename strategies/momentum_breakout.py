"""Momentum Breakout strategy — volume-confirmed breakout with EMA alignment."""
import logging
from typing import List

import numpy as np
import pandas as pd

from config import CONFIG
from data.indicators import compute_indicators, resistance_level, support_level
from strategies.base import BaseStrategy, TradeSignal

logger = logging.getLogger(__name__)


class MomentumBreakoutStrategy(BaseStrategy):
    """
    Entry rules (long/call):
      1. Price closes above the N-period resistance high on the current bar
      2. Volume >= threshold_multiplier × 20-period avg volume
      3. EMA9 > EMA21 > EMA50 (bull alignment)
      4. RSI is between 50 and overbought level (momentum zone)
      5. MACD histogram is positive and rising
      6. Price is above VWAP

    Entry rules (short/put): mirror conditions.
    Stop-loss: 1 ATR below entry (long) / above entry (short).
    Target:    2 ATR above entry (long) / below entry (short) — default 2:1 R:R.
    """

    name = "momentum_breakout"

    def __init__(self):
        self._cfg = CONFIG.strategy
        self._market_cfg = CONFIG.market

    def generate_signals(self, ticker: str, df: pd.DataFrame) -> List[TradeSignal]:
        if df is None or len(df) < max(self._cfg.ema_slow, self._cfg.breakout_lookback) + 5:
            return []

        df = compute_indicators(df.copy())
        signals: List[TradeSignal] = []

        last = df.iloc[-1]
        prev = df.iloc[-2]

        # Require all indicators to be populated
        required = [
            f"ema_{self._cfg.ema_fast}",
            f"ema_{self._cfg.ema_mid}",
            f"ema_{self._cfg.ema_slow}",
            "rsi", "atr", "macd_hist", "vol_ratio", "vwap",
        ]
        if any(pd.isna(last.get(col)) for col in required):
            return []

        resistance = resistance_level(df, self._cfg.breakout_lookback)
        support = support_level(df, self._cfg.breakout_lookback)

        long_signal = self._check_long(last, prev, resistance)
        short_signal = self._check_short(last, prev, support)

        for direction, entry_price in [(long_signal, last["close"]), (short_signal, last["close"])]:
            if not direction:
                continue

            atr = last["atr"]
            if pd.isna(atr) or atr <= 0:
                continue

            if direction == "long":
                stop = round(entry_price - atr, 2)
                target = round(entry_price + 2 * atr, 2)
                signal_direction = "call"
            else:
                stop = round(entry_price + atr, 2)
                target = round(entry_price - 2 * atr, 2)
                signal_direction = "put"

            rr = self._risk_reward(entry_price, target, stop)
            if rr < CONFIG.risk.min_risk_reward:
                continue

            vol_ratio = last.get("vol_ratio", 1.0)
            confidence = self._confidence_score(last, direction)

            sig = TradeSignal(
                ticker=ticker,
                strategy=self.name,
                direction=signal_direction,
                asset_type="equity",
                entry_price=round(entry_price, 2),
                target_price=target,
                stop_price=stop,
                risk_reward=rr,
                confidence=confidence,
                notes=(
                    f"EMA aligned | vol_ratio={vol_ratio:.1f}x | "
                    f"RSI={last['rsi']:.1f} | resistance={resistance:.2f}"
                ),
            )
            signals.append(sig)

        return signals

    def _check_long(self, last: pd.Series, prev: pd.Series, resistance: float) -> str:
        cfg = self._cfg
        ema_fast = f"ema_{cfg.ema_fast}"
        ema_mid = f"ema_{cfg.ema_mid}"
        ema_slow = f"ema_{cfg.ema_slow}"

        if np.isnan(resistance):
            return ""

        breakout = last["close"] > resistance and prev["close"] <= resistance
        if not breakout:
            return ""

        ema_aligned = last[ema_fast] > last[ema_mid] > last[ema_slow]
        rsi_ok = cfg.rsi_oversold < last["rsi"] < cfg.rsi_overbought
        volume_ok = last.get("vol_ratio", 0) >= cfg.volume_threshold_multiplier
        macd_ok = last.get("macd_hist", 0) > 0 and last.get("macd_hist", 0) > prev.get("macd_hist", 0)
        above_vwap = last["close"] > last.get("vwap", 0)

        if all([ema_aligned, rsi_ok, volume_ok, macd_ok, above_vwap]):
            return "long"
        return ""

    def _check_short(self, last: pd.Series, prev: pd.Series, support: float) -> str:
        cfg = self._cfg
        ema_fast = f"ema_{cfg.ema_fast}"
        ema_mid = f"ema_{cfg.ema_mid}"
        ema_slow = f"ema_{cfg.ema_slow}"

        if np.isnan(support):
            return ""

        breakdown = last["close"] < support and prev["close"] >= support
        if not breakdown:
            return ""

        ema_aligned = last[ema_fast] < last[ema_mid] < last[ema_slow]
        rsi_ok = last["rsi"] < cfg.rsi_overbought
        volume_ok = last.get("vol_ratio", 0) >= cfg.volume_threshold_multiplier
        macd_ok = last.get("macd_hist", 0) < 0 and last.get("macd_hist", 0) < prev.get("macd_hist", 0)
        below_vwap = last["close"] < last.get("vwap", float("inf"))

        if all([ema_aligned, rsi_ok, volume_ok, macd_ok, below_vwap]):
            return "short"
        return ""

    def _confidence_score(self, last: pd.Series, direction: str) -> float:
        """Score 0–1 based on how many confluence factors are present."""
        score = 0.5
        cfg = self._cfg

        rsi = last.get("rsi", 50)
        if direction == "long":
            if 55 <= rsi <= 65:
                score += 0.1
            if last.get("macd_hist", 0) > 0:
                score += 0.1
        else:
            if 35 <= rsi <= 45:
                score += 0.1
            if last.get("macd_hist", 0) < 0:
                score += 0.1

        vol_ratio = last.get("vol_ratio", 1)
        if vol_ratio >= 2 * cfg.volume_threshold_multiplier:
            score += 0.15
        elif vol_ratio >= cfg.volume_threshold_multiplier:
            score += 0.07

        bb_width = last.get("bb_width", 0)
        if bb_width and bb_width > 0.05:
            score += 0.05

        return min(round(score, 2), 1.0)

"""Options Flow strategy — unusual options activity as directional signals."""
import logging
from datetime import datetime, date
from typing import List

import pandas as pd

from config import CONFIG
from data.market_data import MarketDataFetcher
from data.options_data import OptionsDataFetcher
from data.indicators import compute_indicators
from strategies.base import BaseStrategy, TradeSignal

logger = logging.getLogger(__name__)


class OptionsFlowStrategy(BaseStrategy):
    """
    Logic:
      1. Scan near-term options (DTE within config window) for unusual activity:
         - Volume / OI ratio >= threshold
         - Absolute volume >= minimum
         - IV >= avg_IV × iv_spike_threshold
      2. Confirm directional bias with equity technicals (EMA, RSI, VWAP)
      3. Large call sweeps → long/call signal on underlying
         Large put sweeps → short/put signal on underlying
      4. Entry: current underlying price (market order)
         Stop: 1 ATR below entry (calls) / above (puts)
         Target: 2 ATR in direction
      5. Recommend buying the flagged option contract itself.
    """

    name = "options_flow"

    def __init__(self):
        self._opt_fetcher = OptionsDataFetcher()
        self._mkt_fetcher = MarketDataFetcher()
        self._cfg = CONFIG.strategy

    def generate_signals(self, ticker: str, df: pd.DataFrame) -> List[TradeSignal]:
        unusual = self._opt_fetcher.scan_unusual_activity(ticker)
        if not unusual:
            return []

        avg_iv = self._opt_fetcher.get_avg_iv(ticker)

        # Filter by IV spike
        filtered = [
            u for u in unusual
            if avg_iv == 0 or u["iv"] >= avg_iv * self._cfg.iv_spike_threshold
        ]
        if not filtered:
            filtered = unusual[:3]  # fallback: top 3 by vol/OI if no IV data

        if df is None or len(df) < self._cfg.ema_slow + 5:
            return []

        df = compute_indicators(df.copy())
        last = df.iloc[-1]

        required = [f"ema_{self._cfg.ema_fast}", f"ema_{self._cfg.ema_mid}", "rsi", "atr"]
        if any(pd.isna(last.get(col)) for col in required):
            return []

        signals: List[TradeSignal] = []

        # Aggregate by option type
        call_flow = [u for u in filtered if u["option_type"] == "call"]
        put_flow = [u for u in filtered if u["option_type"] == "put"]

        call_volume = sum(u["volume"] for u in call_flow)
        put_volume = sum(u["volume"] for u in put_flow)

        dominant_direction = None
        dominant_flow = []
        if call_volume > put_volume * 1.5:
            dominant_direction = "call"
            dominant_flow = call_flow
        elif put_volume > call_volume * 1.5:
            dominant_direction = "put"
            dominant_flow = put_flow
        else:
            return []  # mixed signals — skip

        # Confirm with technicals
        if not self._technicals_confirm(last, dominant_direction):
            return []

        # Pick best contract (highest vol/OI ratio)
        best_contract = max(dominant_flow, key=lambda u: u["vol_oi_ratio"])

        entry = float(last["close"])
        atr = float(last["atr"]) if not pd.isna(last.get("atr")) else entry * 0.01

        if dominant_direction == "call":
            stop = round(entry - atr, 2)
            target = round(entry + 2 * atr, 2)
        else:
            stop = round(entry + atr, 2)
            target = round(entry - 2 * atr, 2)

        rr = self._risk_reward(entry, target, stop)
        if rr < CONFIG.risk.min_risk_reward:
            return []

        total_flow_volume = call_volume + put_volume
        confidence = self._confidence_score(
            dominant_direction, call_volume, put_volume, last, avg_iv, best_contract["iv"]
        )

        sig = TradeSignal(
            ticker=ticker,
            strategy=self.name,
            direction=dominant_direction,
            asset_type="option",
            entry_price=round(entry, 2),
            target_price=target,
            stop_price=stop,
            strike=best_contract.get("strike"),
            expiry=best_contract.get("expiry"),
            option_type=dominant_direction,
            contract_symbol=best_contract.get("contract_symbol"),
            risk_reward=rr,
            confidence=confidence,
            notes=(
                f"Call vol={call_volume:,} | Put vol={put_volume:,} | "
                f"Best contract vol/OI={best_contract['vol_oi_ratio']:.1f} | "
                f"IV={best_contract['iv']:.2%} vs avg={avg_iv:.2%}"
            ),
        )
        signals.append(sig)
        return signals

    def _technicals_confirm(self, last: pd.Series, direction: str) -> bool:
        cfg = self._cfg
        ema_fast = f"ema_{cfg.ema_fast}"
        ema_mid = f"ema_{cfg.ema_mid}"

        rsi = last.get("rsi", 50)
        ema_f = last.get(ema_fast, 0)
        ema_m = last.get(ema_mid, 0)
        close = last.get("close", 0)
        vwap = last.get("vwap", close)

        if direction == "call":
            return (
                ema_f >= ema_m
                and close >= vwap
                and rsi >= 45
                and rsi <= cfg.rsi_overbought
            )
        else:
            return (
                ema_f <= ema_m
                and close <= vwap
                and rsi <= 55
                and rsi >= cfg.rsi_oversold
            )

    def _confidence_score(
        self,
        direction: str,
        call_vol: int,
        put_vol: int,
        last: pd.Series,
        avg_iv: float,
        contract_iv: float,
    ) -> float:
        base = 0.5

        total = call_vol + put_vol
        skew = (call_vol / total) if direction == "call" else (put_vol / total)
        base += min(skew * 0.3, 0.25)

        if avg_iv > 0 and contract_iv > avg_iv:
            iv_factor = min((contract_iv / avg_iv - 1), 1.0)
            base += iv_factor * 0.15

        rsi = last.get("rsi", 50)
        macd_hist = last.get("macd_hist", 0)
        if direction == "call" and rsi > 55 and macd_hist > 0:
            base += 0.1
        elif direction == "put" and rsi < 45 and macd_hist < 0:
            base += 0.1

        return min(round(base, 2), 1.0)

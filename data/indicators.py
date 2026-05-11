"""Technical indicator calculations using pandas-ta."""
import logging
from typing import Optional

import numpy as np
import pandas as pd
import pandas_ta as ta

from config import CONFIG

logger = logging.getLogger(__name__)


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Add all technical indicators to an OHLCV DataFrame in-place."""
    if df.empty or len(df) < 2:
        return df

    cfg = CONFIG.strategy

    # ── EMAs ──────────────────────────────────────────────────────────── #
    df[f"ema_{cfg.ema_fast}"] = ta.ema(df["close"], length=cfg.ema_fast)
    df[f"ema_{cfg.ema_mid}"] = ta.ema(df["close"], length=cfg.ema_mid)
    df[f"ema_{cfg.ema_slow}"] = ta.ema(df["close"], length=cfg.ema_slow)

    # ── RSI ───────────────────────────────────────────────────────────── #
    df["rsi"] = ta.rsi(df["close"], length=cfg.rsi_period)

    # ── VWAP (only meaningful intraday) ──────────────────────────────── #
    if "volume" in df.columns:
        df["vwap"] = _vwap(df)

    # ── Bollinger Bands ──────────────────────────────────────────────── #
    bb = ta.bbands(df["close"], length=cfg.bb_period, std=cfg.bb_std)
    if bb is not None:
        df["bb_upper"] = bb.iloc[:, 0]
        df["bb_mid"] = bb.iloc[:, 1]
        df["bb_lower"] = bb.iloc[:, 2]
        df["bb_width"] = (df["bb_upper"] - df["bb_lower"]) / df["bb_mid"]

    # ── ATR ───────────────────────────────────────────────────────────── #
    df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=cfg.atr_period)

    # ── MACD ─────────────────────────────────────────────────────────── #
    macd = ta.macd(
        df["close"],
        fast=cfg.macd_fast,
        slow=cfg.macd_slow,
        signal=cfg.macd_signal,
    )
    if macd is not None:
        df["macd"] = macd.iloc[:, 0]
        df["macd_signal"] = macd.iloc[:, 1]
        df["macd_hist"] = macd.iloc[:, 2]

    # ── Volume Profile / rolling averages ────────────────────────────── #
    df["vol_ma20"] = df["volume"].rolling(20).mean()
    df["vol_ratio"] = df["volume"] / df["vol_ma20"].replace(0, np.nan)

    return df


def _vwap(df: pd.DataFrame) -> pd.Series:
    """Session VWAP — resets at the start of each trading day."""
    typical = (df["high"] + df["low"] + df["close"]) / 3
    if hasattr(df.index, "date"):
        day_groups = df.groupby(df.index.date)
        vwap_parts = []
        for _, group in day_groups:
            tp = (group["high"] + group["low"] + group["close"]) / 3
            cum_tp_vol = (tp * group["volume"]).cumsum()
            cum_vol = group["volume"].cumsum()
            vwap_parts.append(cum_tp_vol / cum_vol.replace(0, np.nan))
        return pd.concat(vwap_parts).reindex(df.index)
    # Fallback: single-session VWAP
    cum_tp_vol = (typical * df["volume"]).cumsum()
    cum_vol = df["volume"].cumsum()
    return cum_tp_vol / cum_vol.replace(0, np.nan)


def resistance_level(df: pd.DataFrame, lookback: int = None) -> float:
    """Return the highest high over the lookback window (resistance)."""
    lookback = lookback or CONFIG.strategy.breakout_lookback
    if len(df) < lookback:
        return float("nan")
    return float(df["high"].iloc[-lookback:-1].max())


def support_level(df: pd.DataFrame, lookback: int = None) -> float:
    """Return the lowest low over the lookback window (support)."""
    lookback = lookback or CONFIG.strategy.breakout_lookback
    if len(df) < lookback:
        return float("nan")
    return float(df["low"].iloc[-lookback:-1].min())


def volume_profile(df: pd.DataFrame, bins: int = 20) -> pd.DataFrame:
    """Return a simple price/volume histogram (Point of Control)."""
    if df.empty:
        return pd.DataFrame()
    price_bins = pd.cut(df["close"], bins=bins)
    profile = df.groupby(price_bins, observed=True)["volume"].sum().reset_index()
    profile.columns = ["price_range", "volume"]
    profile = profile.sort_values("volume", ascending=False)
    return profile

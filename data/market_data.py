"""Fetches real-time and historical OHLCV data from Yahoo Finance."""
import logging
from datetime import datetime, date
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yfinance as yf
import pytz

from config import CONFIG

logger = logging.getLogger(__name__)
ET = pytz.timezone(CONFIG.market.timezone)


class MarketDataFetcher:
    def __init__(self):
        self._cache: Dict[str, Tuple[datetime, pd.DataFrame]] = {}
        self._cache_ttl_seconds = 60
        self._earnings_cache: Dict[str, Optional[date]] = {}

    def get_historical(
        self,
        ticker: str,
        period: str = None,
        interval: str = None,
    ) -> pd.DataFrame:
        period = period or CONFIG.market.historical_period
        interval = interval or CONFIG.market.daily_interval
        try:
            t = yf.Ticker(ticker)
            df = t.history(period=period, interval=interval, auto_adjust=True)
            if df.empty:
                logger.warning("No historical data for %s", ticker)
                return pd.DataFrame()
            df.index = pd.to_datetime(df.index)
            if df.index.tz is None:
                df.index = df.index.tz_localize("UTC")
            df.index = df.index.tz_convert(ET)
            df.columns = [c.lower() for c in df.columns]
            return df[["open", "high", "low", "close", "volume"]]
        except Exception as exc:
            logger.error("Historical fetch failed for %s: %s", ticker, exc)
            return pd.DataFrame()

    def get_intraday(self, ticker: str, interval: str = None) -> pd.DataFrame:
        interval = interval or CONFIG.market.intraday_interval
        cache_key = f"{ticker}_{interval}"
        now = datetime.now(tz=ET)
        if cache_key in self._cache:
            ts, df = self._cache[cache_key]
            if (now - ts).total_seconds() < self._cache_ttl_seconds:
                return df
        try:
            t = yf.Ticker(ticker)
            df = t.history(period="1d", interval=interval, auto_adjust=True)
            if df.empty:
                return pd.DataFrame()
            df.index = pd.to_datetime(df.index)
            if df.index.tz is None:
                df.index = df.index.tz_localize("UTC")
            df.index = df.index.tz_convert(ET)
            df.columns = [c.lower() for c in df.columns]
            df = df[["open", "high", "low", "close", "volume"]]
            self._cache[cache_key] = (now, df)
            return df
        except Exception as exc:
            logger.error("Intraday fetch failed for %s: %s", ticker, exc)
            return pd.DataFrame()

    def get_quote(self, ticker: str) -> Dict:
        try:
            t = yf.Ticker(ticker)
            info = t.fast_info
            return {
                "ticker": ticker,
                "last_price": getattr(info, "last_price", None),
                "bid": getattr(info, "bid", None),
                "ask": getattr(info, "ask", None),
                "volume": getattr(info, "last_volume", None),
                "market_cap": getattr(info, "market_cap", None),
                "three_month_avg_volume": getattr(info, "three_month_average_volume", None),
            }
        except Exception as exc:
            logger.error("Quote fetch failed for %s: %s", ticker, exc)
            return {"ticker": ticker}

    def get_batch_quotes(self, tickers: List[str]) -> Dict[str, Dict]:
        return {t: self.get_quote(t) for t in tickers}

    def has_upcoming_earnings(self, ticker: str, within_days: int = 3) -> bool:
        if ticker in self._earnings_cache:
            next_date = self._earnings_cache[ticker]
        else:
            try:
                t = yf.Ticker(ticker)
                cal = t.calendar
                if cal is not None and not cal.empty and "Earnings Date" in cal.index:
                    val = cal.loc["Earnings Date"]
                    next_date = pd.to_datetime(val.iloc[0]).date() if hasattr(val, "iloc") else None
                else:
                    next_date = None
            except Exception:
                next_date = None
            self._earnings_cache[ticker] = next_date

        if next_date is None:
            return False
        today = date.today()
        delta = (next_date - today).days
        return 0 <= delta <= within_days

    def is_market_open(self) -> bool:
        now = datetime.now(tz=ET)
        if now.weekday() >= 5:
            return False
        open_time = now.replace(
            hour=int(CONFIG.market.market_open.split(":")[0]),
            minute=int(CONFIG.market.market_open.split(":")[1]),
            second=0,
            microsecond=0,
        )
        close_time = now.replace(
            hour=int(CONFIG.market.market_close.split(":")[0]),
            minute=int(CONFIG.market.market_close.split(":")[1]),
            second=0,
            microsecond=0,
        )
        return open_time <= now <= close_time

    def minutes_to_close(self) -> int:
        now = datetime.now(tz=ET)
        close_time = now.replace(
            hour=int(CONFIG.market.market_close.split(":")[0]),
            minute=int(CONFIG.market.market_close.split(":")[1]),
            second=0,
            microsecond=0,
        )
        delta = (close_time - now).total_seconds()
        return max(0, int(delta / 60))

"""Fetches options chains and detects unusual activity."""
import logging
from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yfinance as yf
import requests

from config import CONFIG

logger = logging.getLogger(__name__)


class OptionsDataFetcher:
    def __init__(self):
        self._tradier_token = CONFIG.broker.tradier_token
        self._sandbox = CONFIG.broker.tradier_sandbox
        self._tradier_base = (
            "https://sandbox.tradier.com/v1"
            if self._sandbox
            else "https://api.tradier.com/v1"
        )

    # ------------------------------------------------------------------ #
    #  Yahoo Finance chain                                                  #
    # ------------------------------------------------------------------ #

    def get_chain_yf(
        self,
        ticker: str,
        expiry: Optional[str] = None,
        min_dte: int = None,
        max_dte: int = None,
    ) -> pd.DataFrame:
        min_dte = min_dte if min_dte is not None else CONFIG.strategy.options_expiry_days_min
        max_dte = max_dte if max_dte is not None else CONFIG.strategy.options_expiry_days_max
        today = date.today()
        try:
            t = yf.Ticker(ticker)
            expiries = t.options
            if not expiries:
                return pd.DataFrame()

            frames = []
            for exp in expiries:
                exp_date = datetime.strptime(exp, "%Y-%m-%d").date()
                dte = (exp_date - today).days
                if expiry:
                    if exp != expiry:
                        continue
                else:
                    if not (min_dte <= dte <= max_dte):
                        continue
                try:
                    chain = t.option_chain(exp)
                    calls = chain.calls.copy()
                    puts = chain.puts.copy()
                    calls["option_type"] = "call"
                    puts["option_type"] = "put"
                    calls["expiry"] = exp
                    puts["expiry"] = exp
                    calls["dte"] = dte
                    puts["dte"] = dte
                    calls["ticker"] = ticker
                    puts["ticker"] = ticker
                    frames.extend([calls, puts])
                except Exception as exc:
                    logger.debug("Chain fetch failed %s %s: %s", ticker, exp, exc)

            if not frames:
                return pd.DataFrame()

            df = pd.concat(frames, ignore_index=True)
            df.columns = [c.lower().replace(" ", "_") for c in df.columns]
            # Normalise column names from yfinance
            rename = {
                "contractsymbol": "contract_symbol",
                "lastradedate": "last_trade_date",
                "lastprice": "last_price",
                "percentchange": "pct_change",
                "impliedvolatility": "iv",
                "inTheMoney": "itm",
            }
            df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})
            df["volume"] = pd.to_numeric(df.get("volume", 0), errors="coerce").fillna(0)
            df["openinterest"] = pd.to_numeric(df.get("openinterest", 0), errors="coerce").fillna(0)
            df["iv"] = pd.to_numeric(df.get("iv", 0), errors="coerce").fillna(0)
            return df
        except Exception as exc:
            logger.error("Options chain failed for %s: %s", ticker, exc)
            return pd.DataFrame()

    # ------------------------------------------------------------------ #
    #  Tradier chain (fallback / richer Greeks)                            #
    # ------------------------------------------------------------------ #

    def _tradier_headers(self) -> Dict:
        return {
            "Authorization": f"Bearer {self._tradier_token}",
            "Accept": "application/json",
        }

    def get_chain_tradier(
        self,
        ticker: str,
        expiry: str,
        greeks: bool = True,
    ) -> pd.DataFrame:
        if not self._tradier_token:
            return pd.DataFrame()
        url = f"{self._tradier_base}/markets/options/chains"
        params = {"symbol": ticker, "expiration": expiry, "greeks": str(greeks).lower()}
        try:
            r = requests.get(url, headers=self._tradier_headers(), params=params, timeout=10)
            r.raise_for_status()
            data = r.json().get("options", {}).get("option", [])
            if not data:
                return pd.DataFrame()
            df = pd.DataFrame(data)
            df["ticker"] = ticker
            return df
        except Exception as exc:
            logger.error("Tradier chain failed %s %s: %s", ticker, expiry, exc)
            return pd.DataFrame()

    def get_expirations_tradier(self, ticker: str) -> List[str]:
        if not self._tradier_token:
            return []
        url = f"{self._tradier_base}/markets/options/expirations"
        params = {"symbol": ticker}
        try:
            r = requests.get(url, headers=self._tradier_headers(), params=params, timeout=10)
            r.raise_for_status()
            dates = r.json().get("expirations", {}).get("date", [])
            return dates if isinstance(dates, list) else [dates]
        except Exception as exc:
            logger.error("Tradier expirations failed %s: %s", ticker, exc)
            return []

    # ------------------------------------------------------------------ #
    #  Unusual activity scanner                                            #
    # ------------------------------------------------------------------ #

    def scan_unusual_activity(self, ticker: str) -> List[Dict]:
        chain = self.get_chain_yf(ticker)
        if chain.empty:
            return []

        cfg = CONFIG.strategy
        results = []
        for _, row in chain.iterrows():
            vol = row.get("volume", 0) or 0
            oi = row.get("openinterest", 0) or 0
            iv = row.get("iv", 0) or 0

            if vol < cfg.unusual_activity_min_volume:
                continue
            vol_oi_ratio = vol / max(oi, 1)
            if vol_oi_ratio < cfg.volume_oi_ratio_min:
                continue

            results.append({
                "ticker": ticker,
                "option_type": row.get("option_type"),
                "strike": row.get("strike"),
                "expiry": row.get("expiry"),
                "dte": row.get("dte"),
                "volume": int(vol),
                "open_interest": int(oi),
                "vol_oi_ratio": round(vol_oi_ratio, 2),
                "iv": round(float(iv), 4),
                "last_price": row.get("lastprice") or row.get("last_price"),
                "bid": row.get("bid"),
                "ask": row.get("ask"),
            })

        results.sort(key=lambda x: x["vol_oi_ratio"], reverse=True)
        return results

    def get_avg_iv(self, ticker: str) -> float:
        """Return mean IV across near-term ATM options as a baseline."""
        try:
            t = yf.Ticker(ticker)
            expiries = t.options
            if not expiries:
                return 0.0
            exp = expiries[0]
            chain = t.option_chain(exp)
            all_iv = pd.concat([chain.calls["impliedVolatility"], chain.puts["impliedVolatility"]])
            return float(all_iv.median())
        except Exception:
            return 0.0

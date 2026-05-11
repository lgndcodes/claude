"""Central configuration for the day trading engine."""
import os
from dataclasses import dataclass, field
from typing import List, Optional
from dotenv import load_dotenv

load_dotenv()


@dataclass
class BrokerConfig:
    provider: str = "alpaca"  # "alpaca" or "tradier"
    # Alpaca
    alpaca_api_key: str = field(default_factory=lambda: os.getenv("ALPACA_API_KEY", ""))
    alpaca_secret_key: str = field(default_factory=lambda: os.getenv("ALPACA_SECRET_KEY", ""))
    alpaca_paper: bool = field(default_factory=lambda: os.getenv("ALPACA_PAPER", "true").lower() == "true")
    # Tradier
    tradier_token: str = field(default_factory=lambda: os.getenv("TRADIER_TOKEN", ""))
    tradier_account_id: str = field(default_factory=lambda: os.getenv("TRADIER_ACCOUNT_ID", ""))
    tradier_sandbox: bool = field(default_factory=lambda: os.getenv("TRADIER_SANDBOX", "true").lower() == "true")


@dataclass
class RiskConfig:
    account_size: float = field(default_factory=lambda: float(os.getenv("ACCOUNT_SIZE", "25000")))
    max_risk_per_trade_pct: float = 1.0       # % of account risked per trade
    max_daily_loss_pct: float = 3.0           # % drawdown triggers auto-shutoff
    max_open_positions: int = 5
    min_risk_reward: float = 2.0              # minimum R:R ratio to take a trade
    position_sizing: str = "fixed_fractional" # "fixed_fractional" or "kelly"
    kelly_fraction: float = 0.25              # conservative Kelly fraction


@dataclass
class StrategyConfig:
    # Momentum Breakout
    ema_fast: int = 9
    ema_mid: int = 21
    ema_slow: int = 50
    rsi_period: int = 14
    rsi_overbought: float = 70.0
    rsi_oversold: float = 30.0
    atr_period: int = 14
    bb_period: int = 20
    bb_std: float = 2.0
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    volume_threshold_multiplier: float = 1.5  # volume must be N× 20-period avg
    breakout_lookback: int = 20               # periods to look back for resistance

    # Options Flow
    iv_spike_threshold: float = 1.3           # IV must be N× 30-day avg
    volume_oi_ratio_min: float = 2.0          # option volume / OI
    unusual_activity_min_volume: int = 500    # minimum contract volume
    options_expiry_days_min: int = 1
    options_expiry_days_max: int = 14         # DTE range for signals


@dataclass
class MarketConfig:
    tickers: List[str] = field(default_factory=lambda: [
        "SPY", "QQQ", "AAPL", "MSFT", "NVDA",
        "TSLA", "AMZN", "META", "GOOGL", "AMD"
    ])
    market_open: str = "09:30"
    market_close: str = "16:00"
    timezone: str = "America/New_York"
    scan_interval_seconds: int = 60
    historical_period: str = "60d"
    intraday_interval: str = "5m"
    daily_interval: str = "1d"
    min_avg_volume: int = 1_000_000


@dataclass
class TradingEngineConfig:
    broker: BrokerConfig = field(default_factory=BrokerConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    market: MarketConfig = field(default_factory=MarketConfig)
    log_dir: str = "logs"
    db_path: str = "trades.db"
    csv_log_path: str = "logs/trades.csv"
    dashboard_refresh_seconds: int = 5
    paper_trading: bool = True


# Singleton config
CONFIG = TradingEngineConfig()

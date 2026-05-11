"""Entry point — CLI and optional FastAPI web layer."""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys

# ── Logging setup ────────────────────────────────────────────────────── #
os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("logs/engine.log"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)


def run_engine():
    from engine import TradingEngine
    eng = TradingEngine()

    def _handle_signal(sig, frame):
        logger.info("Received signal %s — stopping engine", sig)
        eng.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    eng.run()


def run_api():
    """Optional FastAPI web dashboard."""
    try:
        import uvicorn
        from api import app
        uvicorn.run(app, host="0.0.0.0", port=8080, log_level="warning")
    except ImportError:
        logger.error("FastAPI/uvicorn not installed. Run: pip install fastapi uvicorn")
        sys.exit(1)


def run_backtest(tickers, period, strategy_name):
    """Minimal offline backtest — scan historical data for signals."""
    from config import CONFIG
    from data.market_data import MarketDataFetcher
    from strategies.momentum_breakout import MomentumBreakoutStrategy
    from strategies.options_flow import OptionsFlowStrategy
    import pandas as pd

    fetcher = MarketDataFetcher()
    strategies = {
        "momentum_breakout": MomentumBreakoutStrategy(),
        "options_flow": OptionsFlowStrategy(),
    }

    strat = strategies.get(strategy_name)
    if strat is None:
        logger.error("Unknown strategy: %s. Choose: %s", strategy_name, list(strategies))
        sys.exit(1)

    all_signals = []
    for ticker in tickers:
        df = fetcher.get_historical(ticker, period=period, interval="1d")
        if df.empty:
            continue
        # Walk-forward: generate signals at each bar using preceding data
        for i in range(60, len(df)):
            window = df.iloc[:i]
            signals = strat.generate_signals(ticker, window)
            for s in signals:
                all_signals.append({
                    "date": df.index[i].strftime("%Y-%m-%d"),
                    "ticker": s.ticker,
                    "strategy": s.strategy,
                    "direction": s.direction,
                    "entry": s.entry_price,
                    "target": s.target_price,
                    "stop": s.stop_price,
                    "r_r": s.risk_reward,
                    "confidence": s.confidence,
                    "notes": s.notes,
                })

    if not all_signals:
        print("No signals generated.")
        return

    results = pd.DataFrame(all_signals)
    out_path = "logs/backtest_results.csv"
    results.to_csv(out_path, index=False)
    print(f"Backtest complete — {len(results)} signals → {out_path}")
    print(results.groupby(["ticker", "strategy", "direction"]).size().reset_index(name="count"))


# ─────────────────────────────────────────────────────────────────────── #

def main():
    parser = argparse.ArgumentParser(description="Day Trading Strategy Engine")
    sub = parser.add_subparsers(dest="cmd")

    # live / paper trading
    sub.add_parser("run", help="Start live/paper trading engine")

    # web API
    sub.add_parser("api", help="Start FastAPI web dashboard on :8080")

    # backtest
    bt = sub.add_parser("backtest", help="Run offline signal backtest")
    bt.add_argument("--tickers", nargs="+", default=None)
    bt.add_argument("--period", default="1y")
    bt.add_argument("--strategy", default="momentum_breakout",
                    choices=["momentum_breakout", "options_flow"])

    # show config
    sub.add_parser("config", help="Print current configuration")

    args = parser.parse_args()

    if args.cmd == "run" or args.cmd is None:
        run_engine()
    elif args.cmd == "api":
        run_api()
    elif args.cmd == "backtest":
        from config import CONFIG
        tickers = args.tickers or CONFIG.market.tickers
        run_backtest(tickers, args.period, args.strategy)
    elif args.cmd == "config":
        from config import CONFIG
        import json, dataclasses
        print(json.dumps(dataclasses.asdict(CONFIG), indent=2, default=str))


if __name__ == "__main__":
    main()

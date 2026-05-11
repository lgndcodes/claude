"""Core engine loop — orchestrates data, strategies, risk, and execution."""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Dict, List, Optional

import pytz

from config import CONFIG
from data.market_data import MarketDataFetcher
from strategies.base import TradeSignal
from strategies.momentum_breakout import MomentumBreakoutStrategy
from strategies.options_flow import OptionsFlowStrategy
from risk.risk_manager import RiskManager
from execution.broker import BaseBroker, create_broker
from execution.order_manager import ManagedPosition, OrderManager
from dashboard.terminal_dashboard import TerminalDashboard
from dashboard.trade_logger import TradeLogger

logger = logging.getLogger(__name__)
ET = pytz.timezone(CONFIG.market.timezone)


class TradingEngine:
    def __init__(self, broker: Optional[BaseBroker] = None):
        self._cfg = CONFIG
        self._market = MarketDataFetcher()
        self._strategies = [
            MomentumBreakoutStrategy(),
            OptionsFlowStrategy(),
        ]
        self._risk = RiskManager()
        self._broker = broker or create_broker()
        self._order_mgr = OrderManager(self._broker)
        self._dashboard = TerminalDashboard()
        self._trade_logger = TradeLogger()
        self._active_signals: List[TradeSignal] = []
        self._seen_signal_ids: set = set()
        self._running = False

    # ------------------------------------------------------------------ #
    #  Main loop                                                            #
    # ------------------------------------------------------------------ #

    def run(self):
        logger.info("Trading engine starting...")
        self._running = True
        self._dashboard.start_live()

        try:
            while self._running:
                try:
                    self._tick()
                except KeyboardInterrupt:
                    break
                except Exception as exc:
                    logger.error("Engine tick error: %s", exc, exc_info=True)
                    self._dashboard.print_error(str(exc))

                time.sleep(self._cfg.market.scan_interval_seconds)
        finally:
            self._shutdown()

    def _tick(self):
        market_open = self._market.is_market_open()

        # Sync open positions
        self._order_mgr.sync()

        # Log newly closed positions
        for pos in self._order_mgr.closed_positions:
            if pos.status in ("closed", "stopped") and pos.realized_pnl != 0:
                self._risk.record_trade_close(pos.realized_pnl)
                self._trade_logger.log_close(pos)

        # Scan for signals only during market hours
        if market_open and not self._risk.is_shutoff:
            self._scan_signals()

        # Refresh dashboard
        account = self._broker.get_account()
        risk_stats = self._risk.stats_dict()
        logger_stats = self._trade_logger.get_stats()
        renderable = self._dashboard.render(
            signals=self._active_signals,
            positions=self._order_mgr.open_positions,
            account=account,
            risk_stats=risk_stats,
            logger_stats=logger_stats,
            market_open=market_open,
        )
        self._dashboard.update(renderable)

        # End-of-day close
        mins_left = self._market.minutes_to_close()
        if market_open and mins_left <= 5:
            logger.info("5 minutes to close — closing all positions")
            self._order_mgr.close_all()

    def _scan_signals(self):
        tickers = self._cfg.market.tickers
        account = self._broker.get_account()
        account_value = account.get("equity", self._cfg.risk.account_size)

        for ticker in tickers:
            # Skip if already at max open positions
            if self._order_mgr.position_count() >= self._cfg.risk.max_open_positions:
                break

            # Skip tickers with upcoming earnings
            if self._market.has_upcoming_earnings(ticker):
                logger.debug("%s has upcoming earnings — skipping", ticker)
                continue

            # Check minimum average volume
            quote = self._market.get_quote(ticker)
            avg_vol = quote.get("three_month_avg_volume") or 0
            if avg_vol < self._cfg.market.min_avg_volume:
                continue

            # Fetch intraday data
            df = self._market.get_intraday(ticker)
            if df.empty:
                continue

            # Run all strategies
            for strategy in self._strategies:
                try:
                    new_signals = strategy.generate_signals(ticker, df)
                except Exception as exc:
                    logger.error(
                        "Strategy %s failed on %s: %s", strategy.name, ticker, exc
                    )
                    continue

                for signal in new_signals:
                    if signal.id in self._seen_signal_ids:
                        continue
                    self._seen_signal_ids.add(signal.id)

                    # Risk checks and position sizing
                    if not self._risk.validate_signal(signal, account_value):
                        continue

                    signal = self._risk.size_position(
                        signal,
                        account_value,
                        win_rate=self._risk.win_rate or None,
                    )

                    if signal.position_size <= 0:
                        continue

                    self._active_signals.append(signal)
                    self._active_signals = self._active_signals[-50:]  # cap history

                    self._dashboard.print_signal(signal)

                    # Execute
                    pos = self._order_mgr.open_trade(signal)
                    if pos:
                        self._trade_logger.log_open(pos)

    def _shutdown(self):
        logger.info("Engine shutting down — closing all positions")
        self._order_mgr.close_all()
        self._dashboard.stop_live()
        self._running = False
        console_summary = self._trade_logger.get_stats()
        logger.info("Session stats: %s", console_summary)

    def stop(self):
        self._running = False

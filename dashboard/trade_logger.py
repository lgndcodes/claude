"""Logs all trades to SQLite and CSV for backtesting review."""
from __future__ import annotations

import csv
import logging
import os
import sqlite3
from datetime import datetime
from typing import List, Optional

from config import CONFIG
from execution.order_manager import ManagedPosition

logger = logging.getLogger(__name__)

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS trades (
    id          TEXT PRIMARY KEY,
    ticker      TEXT,
    strategy    TEXT,
    direction   TEXT,
    asset_type  TEXT,
    entry_price REAL,
    stop_price  REAL,
    target_price REAL,
    strike      REAL,
    expiry      TEXT,
    contract_symbol TEXT,
    shares      INTEGER,
    contracts   INTEGER,
    position_size REAL,
    risk_amount REAL,
    risk_reward REAL,
    confidence  REAL,
    status      TEXT,
    opened_at   TEXT,
    closed_at   TEXT,
    realized_pnl REAL,
    notes       TEXT
);
"""

_CSV_FIELDS = [
    "id", "ticker", "strategy", "direction", "asset_type",
    "entry_price", "stop_price", "target_price",
    "strike", "expiry", "contract_symbol",
    "shares", "contracts", "position_size", "risk_amount", "risk_reward",
    "confidence", "status", "opened_at", "closed_at", "realized_pnl", "notes",
]


class TradeLogger:
    def __init__(self):
        self._db_path = CONFIG.db_path
        self._csv_path = CONFIG.csv_log_path
        os.makedirs(os.path.dirname(self._csv_path), exist_ok=True)
        self._init_db()
        self._init_csv()

    # ------------------------------------------------------------------ #
    #  SQLite                                                               #
    # ------------------------------------------------------------------ #

    def _init_db(self):
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(_CREATE_TABLE)

    def _upsert_db(self, pos: ManagedPosition):
        sig = pos.signal
        row = (
            sig.id, sig.ticker, sig.strategy, sig.direction, sig.asset_type,
            sig.entry_price, sig.stop_price, sig.target_price,
            sig.strike, sig.expiry, sig.contract_symbol,
            sig.shares, sig.contracts, sig.position_size,
            sig.risk_amount, sig.risk_reward, sig.confidence,
            pos.status,
            pos.opened_at.isoformat() if pos.opened_at else None,
            pos.closed_at.isoformat() if pos.closed_at else None,
            pos.realized_pnl,
            sig.notes,
        )
        sql = """
            INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                status=excluded.status,
                closed_at=excluded.closed_at,
                realized_pnl=excluded.realized_pnl
        """
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(sql, row)

    # ------------------------------------------------------------------ #
    #  CSV                                                                  #
    # ------------------------------------------------------------------ #

    def _init_csv(self):
        if not os.path.exists(self._csv_path):
            with open(self._csv_path, "w", newline="") as f:
                csv.DictWriter(f, fieldnames=_CSV_FIELDS).writeheader()

    def _append_csv(self, pos: ManagedPosition):
        sig = pos.signal
        row = {
            "id": sig.id,
            "ticker": sig.ticker,
            "strategy": sig.strategy,
            "direction": sig.direction,
            "asset_type": sig.asset_type,
            "entry_price": sig.entry_price,
            "stop_price": sig.stop_price,
            "target_price": sig.target_price,
            "strike": sig.strike,
            "expiry": sig.expiry,
            "contract_symbol": sig.contract_symbol,
            "shares": sig.shares,
            "contracts": sig.contracts,
            "position_size": sig.position_size,
            "risk_amount": sig.risk_amount,
            "risk_reward": sig.risk_reward,
            "confidence": sig.confidence,
            "status": pos.status,
            "opened_at": pos.opened_at.isoformat() if pos.opened_at else "",
            "closed_at": pos.closed_at.isoformat() if pos.closed_at else "",
            "realized_pnl": pos.realized_pnl,
            "notes": sig.notes,
        }
        with open(self._csv_path, "a", newline="") as f:
            csv.DictWriter(f, fieldnames=_CSV_FIELDS).writerow(row)

    # ------------------------------------------------------------------ #
    #  Public API                                                           #
    # ------------------------------------------------------------------ #

    def log_open(self, pos: ManagedPosition):
        try:
            self._upsert_db(pos)
        except Exception as exc:
            logger.error("TradeLogger log_open failed: %s", exc)

    def log_close(self, pos: ManagedPosition):
        try:
            self._upsert_db(pos)
            self._append_csv(pos)
        except Exception as exc:
            logger.error("TradeLogger log_close failed: %s", exc)

    def get_all_trades(self) -> List[dict]:
        try:
            with sqlite3.connect(self._db_path) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute("SELECT * FROM trades ORDER BY opened_at DESC").fetchall()
                return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("TradeLogger get_all_trades failed: %s", exc)
            return []

    def get_stats(self) -> dict:
        trades = self.get_all_trades()
        closed = [t for t in trades if t["status"] in ("closed", "stopped")]
        wins = [t for t in closed if t["realized_pnl"] > 0]
        losses = [t for t in closed if t["realized_pnl"] <= 0]
        total_pnl = sum(t["realized_pnl"] for t in closed)
        return {
            "total_trades": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / len(closed), 3) if closed else 0.0,
            "total_pnl": round(total_pnl, 2),
            "avg_win": round(sum(t["realized_pnl"] for t in wins) / len(wins), 2) if wins else 0,
            "avg_loss": round(sum(t["realized_pnl"] for t in losses) / len(losses), 2) if losses else 0,
        }

"""Optional FastAPI web dashboard — read-only view of engine state."""
from __future__ import annotations

import threading
from typing import Dict, List, Optional

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from config import CONFIG
from dashboard.trade_logger import TradeLogger
from risk.risk_manager import RiskManager

app = FastAPI(title="Day Trading Engine", version="1.0.0")

# Shared state — populated by the engine when running alongside the API
_engine_ref: Optional[object] = None
_trade_logger = TradeLogger()
_risk_manager = RiskManager()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/config")
def get_config():
    import dataclasses
    return dataclasses.asdict(CONFIG)


@app.get("/signals")
def get_signals():
    if _engine_ref and hasattr(_engine_ref, "_active_signals"):
        return [vars(s) for s in _engine_ref._active_signals[-50:]]
    return []


@app.get("/positions")
def get_positions():
    if _engine_ref and hasattr(_engine_ref, "_order_mgr"):
        return [
            {
                "ticker": p.ticker,
                "strategy": p.signal.strategy,
                "direction": p.signal.direction,
                "qty": p.filled_qty,
                "entry": p.filled_avg_price,
                "current": p.current_price,
                "unrealized_pnl": round(p.unrealized_pnl, 2),
                "status": p.status,
            }
            for p in _engine_ref._order_mgr.open_positions
        ]
    return []


@app.get("/trades")
def get_trades(limit: int = 100):
    trades = _trade_logger.get_all_trades()
    return trades[:limit]


@app.get("/stats")
def get_stats():
    return {
        "risk": _risk_manager.stats_dict(),
        "logger": _trade_logger.get_stats(),
    }


@app.get("/account")
def get_account():
    if _engine_ref and hasattr(_engine_ref, "_broker"):
        return _engine_ref._broker.get_account()
    return {}

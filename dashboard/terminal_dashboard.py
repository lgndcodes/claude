"""Rich terminal dashboard for the day trading engine."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, List, Optional

import pytz
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich import box

from config import CONFIG
from execution.order_manager import ManagedPosition
from strategies.base import TradeSignal

logger = logging.getLogger(__name__)
ET = pytz.timezone(CONFIG.market.timezone)
console = Console()


def _colored_pnl(pnl: float) -> Text:
    color = "green" if pnl >= 0 else "red"
    return Text(f"${pnl:+.2f}", style=color)


def _signal_direction_style(direction: str) -> str:
    return "bold green" if direction in ("long", "call") else "bold red"


class TerminalDashboard:
    def __init__(self):
        self._live: Optional[Live] = None

    # ------------------------------------------------------------------ #
    #  Renderable builders                                                  #
    # ------------------------------------------------------------------ #

    def _header(self, market_open: bool, account: Dict, risk_stats: Dict) -> Panel:
        now = datetime.now(tz=ET).strftime("%Y-%m-%d %H:%M:%S ET")
        status = "[bold green]MARKET OPEN[/]" if market_open else "[bold red]MARKET CLOSED[/]"
        shutoff = "[bold red] ⛔ SHUTOFF ACTIVE[/]" if risk_stats.get("shutoff") else ""
        equity = account.get("equity", account.get("portfolio_value", 0))
        pnl = risk_stats.get("daily_pnl", 0)
        pnl_str = f"[{'green' if pnl >= 0 else 'red'}]${pnl:+.2f}[/]"
        content = (
            f"[bold cyan]Day Trading Engine[/]  {status}{shutoff}\n"
            f"[dim]{now}[/]   "
            f"Equity: [bold]${equity:,.2f}[/]   "
            f"Daily P&L: {pnl_str}   "
            f"Win Rate: [bold]{risk_stats.get('win_rate', 0):.1%}[/]   "
            f"Profit Factor: [bold]{risk_stats.get('profit_factor', 0):.2f}[/]"
        )
        return Panel(content, title="Status", border_style="cyan")

    def _signals_table(self, signals: List[TradeSignal]) -> Panel:
        table = Table(box=box.SIMPLE_HEAD, show_header=True, header_style="bold magenta")
        table.add_column("ID", width=8)
        table.add_column("Ticker", width=8)
        table.add_column("Strategy", width=18)
        table.add_column("Dir", width=5)
        table.add_column("Entry", width=8, justify="right")
        table.add_column("Target", width=8, justify="right")
        table.add_column("Stop", width=8, justify="right")
        table.add_column("R:R", width=5, justify="right")
        table.add_column("Size $", width=9, justify="right")
        table.add_column("Strike/Expiry", width=14)
        table.add_column("Conf", width=6, justify="right")
        table.add_column("Notes", width=40)

        for s in signals[-20:]:
            dir_style = _signal_direction_style(s.direction)
            table.add_row(
                s.id,
                s.ticker,
                s.strategy,
                Text(s.direction.upper(), style=dir_style),
                f"{s.entry_price:.2f}",
                f"{s.target_price:.2f}",
                f"{s.stop_price:.2f}",
                f"{s.risk_reward:.1f}x",
                f"${s.position_size:,.0f}",
                f"{s.strike or ''}  {s.expiry or ''}",
                f"{s.confidence:.0%}",
                s.notes[:38],
            )
        return Panel(table, title=f"Active Signals ({len(signals)})", border_style="magenta")

    def _positions_table(self, positions: List[ManagedPosition]) -> Panel:
        table = Table(box=box.SIMPLE_HEAD, show_header=True, header_style="bold yellow")
        table.add_column("Ticker", width=8)
        table.add_column("Strategy", width=18)
        table.add_column("Dir", width=5)
        table.add_column("Qty", width=6, justify="right")
        table.add_column("Entry", width=8, justify="right")
        table.add_column("Current", width=8, justify="right")
        table.add_column("Stop", width=8, justify="right")
        table.add_column("Target", width=8, justify="right")
        table.add_column("Unr. P&L", width=10, justify="right")
        table.add_column("Status", width=8)

        for p in positions:
            dir_style = _signal_direction_style(p.signal.direction)
            table.add_row(
                p.ticker,
                p.signal.strategy,
                Text(p.signal.direction.upper(), style=dir_style),
                str(p.filled_qty),
                f"{p.filled_avg_price:.2f}",
                f"{p.current_price:.2f}",
                f"{p.signal.stop_price:.2f}",
                f"{p.signal.target_price:.2f}",
                _colored_pnl(p.unrealized_pnl),
                p.status,
            )
        return Panel(
            table,
            title=f"Open Positions ({len(positions)})",
            border_style="yellow",
        )

    def _stats_panel(self, risk_stats: Dict, logger_stats: Dict) -> Panel:
        content = (
            f"Trades Today: [bold]{risk_stats.get('total_trades', 0)}[/]   "
            f"Wins: [green]{risk_stats.get('wins', 0)}[/]   "
            f"Losses: [red]{risk_stats.get('losses', 0)}[/]\n"
            f"Avg Win: [green]${risk_stats.get('avg_win', 0):.2f}[/]   "
            f"Avg Loss: [red]${risk_stats.get('avg_loss', 0):.2f}[/]\n"
            f"All-Time Trades: [bold]{logger_stats.get('total_trades', 0)}[/]   "
            f"All-Time P&L: [bold]${logger_stats.get('total_pnl', 0):.2f}[/]"
        )
        return Panel(content, title="Statistics", border_style="blue")

    # ------------------------------------------------------------------ #
    #  Render full layout                                                   #
    # ------------------------------------------------------------------ #

    def render(
        self,
        signals: List[TradeSignal],
        positions: List[ManagedPosition],
        account: Dict,
        risk_stats: Dict,
        logger_stats: Dict,
        market_open: bool,
    ):
        layout = Layout()
        layout.split_column(
            Layout(self._header(market_open, account, risk_stats), size=4),
            Layout(name="middle"),
            Layout(self._stats_panel(risk_stats, logger_stats), size=6),
        )
        layout["middle"].split_row(
            Layout(self._signals_table(signals), ratio=2),
            Layout(self._positions_table(positions), ratio=1),
        )
        return layout

    # ------------------------------------------------------------------ #
    #  Live mode                                                            #
    # ------------------------------------------------------------------ #

    def start_live(self):
        self._live = Live(console=console, refresh_per_second=0.5, screen=True)
        self._live.start()

    def stop_live(self):
        if self._live:
            self._live.stop()

    def update(self, renderable):
        if self._live:
            self._live.update(renderable)

    def print_signal(self, signal: TradeSignal):
        dir_color = "green" if signal.direction in ("long", "call") else "red"
        console.print(
            f"[bold cyan][SIGNAL][/] [{dir_color}]{signal.direction.upper()}[/] "
            f"[bold]{signal.ticker}[/] via [italic]{signal.strategy}[/] "
            f"entry={signal.entry_price:.2f} target={signal.target_price:.2f} "
            f"stop={signal.stop_price:.2f} R:R={signal.risk_reward:.1f}x "
            f"size=${signal.position_size:,.0f} conf={signal.confidence:.0%}"
        )

    def print_error(self, msg: str):
        console.print(f"[bold red][ERROR][/] {msg}")

    def print_info(self, msg: str):
        console.print(f"[dim]{msg}[/]")

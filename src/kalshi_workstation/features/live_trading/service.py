"""Manual trading view: quotes, positions, resting orders, and activity.

The markets shown are the configured event's (config.json) plus any added from the
page, which are saved to `live_markets.json`. Prices are integer cents; money
totals are dollars. One instance per application.
"""
import asyncio
import datetime
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from kalshi_workstation.core.activity import ActivityLog
from kalshi_workstation.core.exchange.kalshi import get_resting_orders
from kalshi_workstation.core.execution.mode import ExecutionMode
from kalshi_workstation.core.market_data import get_market_summary
from kalshi_workstation.core.persistence import write_json_atomic
from kalshi_workstation.core.portfolio import Portfolio
from kalshi_workstation.core.positions import compute_positions

logger = logging.getLogger(__name__)


def sanitize_json(df: pd.DataFrame):
    """Records with JSON-safe numbers (NaN/inf become 0)."""
    clean = df.replace([np.inf, -np.inf, None], np.nan).fillna(0)
    return json.loads(clean.to_json(orient="records"))


class LiveTrading:
    def __init__(self, mode: ExecutionMode, portfolio: Portfolio, event_ticker: str | None,
                 added_markets_path: Path | None = None,
                 poll_interval_s: float = 0.5, resting_interval_s: float = 3.0):
        self.mode = mode
        self.portfolio = portfolio
        self.event_ticker = event_ticker
        self.added_markets_path = added_markets_path
        self.added_markets = self.load_added_markets()
        self.poll_interval_s = poll_interval_s
        self.resting_interval_s = resting_interval_s
        self.markets = None
        self.positions = None
        self.resting_orders = []
        self.activity = ActivityLog()
        self.last_pull = None

    def load_added_markets(self) -> list[str]:
        path = self.added_markets_path
        if path is None or not path.exists():
            return []
        try:
            tickers = json.loads(path.read_text())["markets"]
            return [t for t in tickers if isinstance(t, str) and t]
        except Exception as exc:
            logger.error("Could not load %s: %s", path.name, exc)
            return []

    def save_added_markets(self, tickers: list[str]):
        """Persist the list before making it active, like the arbitrage groups."""
        if self.added_markets_path is not None:
            write_json_atomic(self.added_markets_path, {"markets": tickers})
        self.added_markets = tickers

    def has_markets(self) -> bool:
        return bool(self.event_ticker or self.added_markets)

    def market(self, ticker):
        return next((m for m in self.markets or [] if m["market_ticker"] == ticker), None)

    def status(self):
        return {
            "markets": self.markets,
            "positions": self.positions,
            "messages": self.activity.entries,
            "last_pull": self.last_pull,
            "user_info": self.portfolio.balance(),
            "dry_run": self.mode.dry_run,
            "event_ticker": self.event_ticker,
            "added_markets": self.added_markets,
        }

    async def poll_markets_once(self):
        added = list(self.added_markets)
        markets = await asyncio.to_thread(get_market_summary, self.event_ticker, added)
        positions = await asyncio.to_thread(compute_positions, self.event_ticker, markets, added)
        self.markets = sanitize_json(markets)
        self.positions = sanitize_json(positions)
        self.last_pull = datetime.datetime.now(datetime.UTC).isoformat()

    async def run_markets(self):
        if not self.has_markets():
            self.activity.add("INFO", "No markets yet: add one by ticker, or set event_ticker in config.json.")
        while True:
            if not self.has_markets():         # everything was removed, or nothing added yet
                self.markets, self.positions = [], []
            else:
                try:
                    await self.poll_markets_once()
                    self.activity.report("Market polling")
                except Exception as exc:
                    self.activity.report("Market polling", exc)
            await asyncio.sleep(self.poll_interval_s)

    async def run_resting(self):
        while True:
            if not self.has_markets():
                self.resting_orders = []
            else:
                try:
                    self.resting_orders = await asyncio.to_thread(
                        get_resting_orders, self.event_ticker, list(self.added_markets))
                    self.activity.report("Resting order polling")
                except Exception as exc:
                    self.activity.report("Resting order polling", exc)
            await asyncio.sleep(self.resting_interval_s)

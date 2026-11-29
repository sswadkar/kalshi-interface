"""The account-wide resting-order monitor, against a scripted exchange."""
import pytest

from kalshi_workstation.core.exchange import kalshi
from kalshi_workstation.features.liquidity_monitor import routes

MARKETS = [
    {"ticker": "EVT-A", "event_ticker": "EVT", "title": "A", "yes_sub_title": "A wins",
     "yes_bid_dollars": "0.50", "yes_ask_dollars": "0.60", "no_bid_dollars": "0.40", "no_ask_dollars": "0.50",
     "yes_bid_size_fp": "10", "yes_ask_size_fp": "50", "status": "active"},
    {"ticker": "EVT-B", "event_ticker": "EVT", "title": "B", "yes_sub_title": "B wins",
     "yes_bid_dollars": "0.65", "yes_ask_dollars": "0.70", "no_bid_dollars": "0.35", "no_ask_dollars": "0.40",
     "yes_bid_size_fp": "5", "yes_ask_size_fp": "5", "status": "active"},
]
ORDER_PAGES = [
    {"orders": [
        {"order_id": "o1", "ticker": "EVT-A", "side": "yes", "action": "buy", "yes_price_dollars": "0.50",
         "remaining_count_fp": "10", "client_order_id": "manual-1", "book_side": "bid"},
        {"order_id": "o2", "ticker": "EVT-B", "side": "no", "action": "buy", "no_price_dollars": "0.30",
         "remaining_count_fp": "4", "client_order_id": "manual-2", "book_side": "ask"},
    ], "next_cursor": "page2"},
    {"orders": [
        {"order_id": "o3", "ticker": "EVT-A", "side": "yes", "action": "sell", "yes_price_dollars": "0.60",
         "remaining_count_fp": "20", "client_order_id": "LP-auto", "book_side": "ask"},
    ], "next_cursor": None},
]
PROGRAM = {"ticker": "EVT-A", "series": "EVT", "target_size": 10.0, "discount_factor": 0.5,
           "daily_dollars": 10.0, "reward_dollars": 70.0, "days_left": 7.0}


class Response:
    status_code, ok, text, reason = 200, True, "", "OK"

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body

    def raise_for_status(self):
        pass


@pytest.fixture
def exchange(monkeypatch):
    calls = []

    def send(method, path, params=None, data=None, retry_429=True):
        calls.append((path, dict(params or {})))
        if path == "/trade-api/v2/portfolio/orders":
            return Response(ORDER_PAGES[1] if (params or {}).get("cursor") == "page2" else ORDER_PAGES[0])
        if path == "/trade-api/v2/markets":
            return Response({"markets": MARKETS})
        if path == "/trade-api/v2/markets/EVT-A/orderbook":
            return Response({"orderbook_fp": {"yes_dollars": [["0.50", "10"]], "no_dollars": []}})
        if path.endswith("/queue_position"):
            return Response({"queue_position_fp": {"o1": "0", "o3": "5"}[path.split("/")[-2]]})
        raise AssertionError(f"unexpected request {path}")

    monkeypatch.setattr(kalshi, "_send", send)
    return calls


def test_orders_report_position_exposure_and_reward(exchange):
    result = routes.api_liquidity_orders(programs={"EVT-A": PROGRAM})
    rows = {row["order_id"]: row for row in result["orders"]}

    # Alone at the best bid, first in line, and the only qualifying size: full share.
    assert {
        k: rows["o1"][k] for k in ("price", "best", "at_top", "only", "queue_ahead", "reward_daily",
                                   "automated", "incentivized", "event", "sub_title")
    } == {"price": 50, "best": 50, "at_top": True, "only": True, "queue_ahead": 0.0,
          "reward_daily": 5.0, "automated": False, "incentivized": True, "event": "EVT",
          "sub_title": "A wins"}
    # Below the best NO bid: not at top, no queue lookup, not incentivized.
    assert (rows["o2"]["at_top"], rows["o2"]["best"], rows["o2"]["queue_ahead"],
            rows["o2"]["reward_daily"], rows["o2"]["incentivized"]) == (False, 35, None, None, False)
    # Automated sell at the best ask, behind 5 contracts; its NO-bid side misses the target.
    assert (rows["o3"]["at_top"], rows["o3"]["only"], rows["o3"]["queue_ahead"],
            rows["o3"]["automated"], rows["o3"]["reward_daily"]) == (True, False, 5.0, True, 0.0)

    assert [r["order_id"] for r in result["orders"]] == ["o3", "o1", "o2"]
    assert (result["count"], result["at_top"], result["reward_daily_total"],
            result["incentivized_count"]) == (3, 2, 5.0, 2)

    paths = [path for path, _ in exchange]
    assert paths.count("/trade-api/v2/portfolio/orders") == 2          # both pages
    assert paths.count("/trade-api/v2/markets") == 1                    # one batched request
    assert paths.count("/trade-api/v2/markets/EVT-A/orderbook") == 1    # cached per market
    assert sum(p.endswith("/queue_position") for p in paths) == 2       # at-top orders only

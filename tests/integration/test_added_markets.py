"""Markets added to the live trader by ticker, beyond the configured event."""
import asyncio
import json

import pandas as pd
import pytest
import requests

from kalshi_workstation.core import market_data, positions
from kalshi_workstation.core.exchange import kalshi
from kalshi_workstation.features.live_trading import routes, service


def exchange_market(ticker, event="OTHER-EVENT", status="active"):
    return {"ticker": ticker, "event_ticker": event, "status": status, "yes_sub_title": ticker,
            "yes_bid_dollars": "0.2000", "yes_ask_dollars": "0.2200",
            "no_bid_dollars": "0.7800", "no_ask_dollars": "0.8000"}


@pytest.fixture
def lookup(monkeypatch):
    """The single-market lookup the add route makes; set `.market` or `.error` per test."""
    class Lookup:
        market = exchange_market("NEW-1")
        error = None

        def __call__(self, path, params=None):
            assert path == f"/trade-api/v2/markets/{self.market['ticker']}"
            if self.error:
                raise self.error
            return {"market": self.market}
    fake = Lookup()
    monkeypatch.setattr(routes, "kalshi_get", fake)
    return fake


def test_added_market_is_saved_and_survives_a_restart(client, lookup, tmp_path):
    response = client.post("/api/markets", json={"ticker": "  new-1 "})
    assert response.status_code == 200
    assert response.json()["added_markets"] == ["NEW-1"]
    assert json.loads((tmp_path / "live_markets.json").read_text()) == {"markets": ["NEW-1"]}
    assert client.get("/api/status").json()["added_markets"] == ["NEW-1"]
    assert "Added market NEW-1" in client.get("/api/status").json()["messages"][0]["text"]

    from kalshi_workstation.app import create_app
    assert create_app(data_dir=tmp_path, with_extensions=False).state.live_trading.added_markets == ["NEW-1"]


@pytest.mark.parametrize("market,error,status,message", [
    (exchange_market("NEW-1", status="closed"), None, 400, "not open for trading (status: closed)"),
    (exchange_market("NEW-1", event="SYNTHETIC-EVENT"), None, 400, "already in the live trader"),
    (exchange_market("NEW-1"), requests.HTTPError(response=type("R", (), {"status_code": 404})()), 404,
     "not found on Kalshi"),
    (exchange_market("NEW-1"), requests.ConnectionError("synthetic outage"), 502, "synthetic outage"),
])
def test_add_rejects_markets_that_cannot_be_traded_here(client, lookup, tmp_path, market, error, status, message):
    lookup.market, lookup.error = market, error
    response = client.post("/api/markets", json={"ticker": "NEW-1"})
    assert response.status_code == status
    assert message in response.json()["error"]
    assert not (tmp_path / "live_markets.json").exists()


def test_add_rejects_duplicates_and_tickers_that_are_not_tickers(client, lookup):
    assert client.post("/api/markets", json={"ticker": "NEW-1"}).status_code == 200
    assert client.post("/api/markets", json={"ticker": "NEW-1"}).status_code == 400
    for bad in ("", "../portfolio/balance", "A/B", "A B", "-LEADING"):
        assert client.post("/api/markets", json={"ticker": bad}).status_code == 422, bad


def test_remove_only_affects_added_markets(client, lookup, tmp_path):
    client.post("/api/markets", json={"ticker": "NEW-1"})
    assert client.delete("/api/markets/NEW-1").json() == {"added_markets": []}
    assert json.loads((tmp_path / "live_markets.json").read_text()) == {"markets": []}
    assert client.delete("/api/markets/NEW-1").status_code == 404


def test_a_corrupt_saved_list_starts_empty(tmp_path):
    (tmp_path / "live_markets.json").write_text("{not json")
    from kalshi_workstation.app import create_app
    assert create_app(data_dir=tmp_path, with_extensions=False).state.live_trading.added_markets == []


# ---------- what the polling loop fetches ----------

def test_summary_appends_added_markets_after_the_event(monkeypatch):
    calls = []

    def get(path, params=None):
        calls.append(params)
        if "event_ticker" in params:
            return {"markets": [exchange_market("EVT-A", event="EVT")]}
        return {"markets": [exchange_market(t) for t in params["tickers"].split(",") if t != "GONE"]}

    monkeypatch.setattr(market_data, "kalshi_get", get)
    rows = market_data.get_market_summary("EVT", ["NEW-1", "EVT-A", "GONE", "NEW-1"]).to_dict("records")
    assert [(r["market_ticker"], r["added"]) for r in rows] == [("EVT-A", False), ("NEW-1", True)]
    assert calls[1] == {"tickers": "NEW-1,GONE", "limit": 1000}   # event market not refetched
    assert rows[1]["yes_ask"] == 22

    calls.clear()
    assert [r["market_ticker"] for r in market_data.get_market_summary(None, ["NEW-1"]).to_dict("records")] == ["NEW-1"]
    assert len(calls) == 1                                         # no event request without an event


def test_positions_for_added_markets_come_from_one_filtered_request(monkeypatch):
    calls = []
    paid = {"fees_paid_dollars": "0", "realized_pnl_dollars": "0"}

    def get(path, params=None):
        calls.append(params)
        if "event_ticker" in params:
            return {"market_positions": [{"ticker": "EVT-A", "position_fp": "3", "market_exposure_dollars": "1.5", **paid}]}
        return {"market_positions": [
            {"ticker": "NEW-1", "position_fp": "-4", "market_exposure_dollars": "3.2", **paid},
            {"ticker": "UNRELATED", "position_fp": "9", "market_exposure_dollars": "1", **paid}], "cursor": ""}

    monkeypatch.setattr(positions, "kalshi_get", get)
    monkeypatch.setattr(kalshi, "kalshi_get", get)
    markets = pd.DataFrame([{"market_ticker": t, "yes_bid_effective": 18.0, "no_bid_effective": 76.0}
                            for t in ("EVT-A", "NEW-1")])
    rows = positions.compute_positions("EVT", markets, ["NEW-1"]).to_dict("records")
    assert [(r["ticker"], r["net_yes_position"], r["liquidation_value"]) for r in rows] == [
        ("EVT-A", 3.0, 0.54), ("NEW-1", -4.0, 3.04)]
    assert calls[1] == {"count_filter": "position", "limit": 1000}


def test_resting_orders_for_added_markets_take_two_more_requests(monkeypatch):
    calls = []

    def get(path, params=None):
        calls.append((path.rsplit("/", 1)[-1], params))
        if path.endswith("queue_positions"):
            return {"queue_positions": [{"order_id": "n1", "queue_position_fp": "7"}]}
        if "event_ticker" in params:
            return {"orders": [{"order_id": "e1", "ticker": "EVT-A", "side": "yes", "yes_price_dollars": "0.4"}]}
        return {"orders": [
            {"order_id": "e1", "ticker": "EVT-A", "side": "yes", "yes_price_dollars": "0.4"},
            {"order_id": "n1", "ticker": "NEW-1", "side": "no", "no_price_dollars": "0.7"},
            {"order_id": "x1", "ticker": "UNRELATED", "side": "yes", "yes_price_dollars": "0.1"}]}

    monkeypatch.setattr(kalshi, "kalshi_get", get)
    orders = kalshi.get_resting_orders("EVT", ["NEW-1"])
    assert [(o["order_id"], o["price"], o["queue_position"]) for o in orders] == [
        ("e1", 40, None), ("n1", 70, 7.0)]
    assert len(calls) == 4
    assert calls[3] == ("queue_positions", {"market_tickers": "NEW-1"})


def test_the_live_trader_polls_added_markets_without_an_event(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(service, "get_market_summary", lambda event, added: seen.append((event, added)) or
                        pd.DataFrame([{"market_ticker": "NEW-1", "added": True}]))
    monkeypatch.setattr(service, "compute_positions", lambda event, markets, added: pd.DataFrame())
    live = service.LiveTrading(mode=None, portfolio=None, event_ticker=None,
                               added_markets_path=tmp_path / "live_markets.json")
    assert not live.has_markets()

    async def scenario():
        live.poll_interval_s = 0.01
        task = asyncio.create_task(live.run_markets())
        await asyncio.sleep(0.05)
        assert seen == [] and live.markets == []          # nothing to fetch yet
        live.save_added_markets(["NEW-1"])
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(scenario())
    assert seen and seen[0] == (None, ["NEW-1"])
    assert live.markets == [{"market_ticker": "NEW-1", "added": True}]
    assert "No markets yet" in live.activity.entries[-1]["text"]

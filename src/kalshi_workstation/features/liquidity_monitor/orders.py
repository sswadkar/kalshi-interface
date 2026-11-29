"""Account-wide resting-order monitor: where each order sits in the book, how many
contracts are ahead of it, and what it is estimated to earn from the liquidity
incentive program. Read-only. Blocking; FastAPI runs the route in a worker thread."""
from kalshi_workstation.core.exchange.kalshi import get_all_pages, kalshi_get
from kalshi_workstation.core.execution.orders import AUTOMATED_ORDER_PREFIX
from kalshi_workstation.core.liquidity import estimated_daily_reward
from kalshi_workstation.core.market_data import fetch_markets, get_orderbook
from kalshi_workstation.core.prices import dollars_to_cents, to_number


def resting_order_report(programs):
    """Every resting order on the account, with top-of-book status and estimated reward.

    An order at the inside price is next in line to be filled; `queue_ahead == 0`
    means it is first. Requests: the order pages, one batched market request, one
    order book per incentivized market, and one queue position per at-top order.
    """
    orders = get_all_pages("/trade-api/v2/portfolio/orders", "orders",
                           {"status": "resting", "limit": 200})
    try:
        markets = fetch_markets([o.get("ticker") for o in orders if o.get("ticker")])
    except Exception:
        markets = {}

    books = {}

    def book(ticker):
        if ticker not in books:
            try:
                books[ticker] = get_orderbook(ticker)
            except Exception:
                books[ticker] = {}
        return books[ticker]

    rows = [_order_row(o, markets.get(o.get("ticker"), {}), programs, book) for o in orders]

    # Queue position only for at-top orders, which bounds the extra requests.
    for row in rows:
        if row["at_top"] and row["order_id"]:
            try:
                queue = kalshi_get(f"/trade-api/v2/portfolio/orders/{row['order_id']}/queue_position")
                row["queue_ahead"] = to_number(queue.get("queue_position_fp"))
            except Exception:
                pass

    rows.sort(key=lambda r: (r["event"] or "", r["ticker"] or "", -r["price"]))
    return {"orders": rows, "count": len(rows),
            "at_top": sum(1 for r in rows if r["at_top"]),
            "reward_daily_total": round(sum(r["reward_daily"] or 0 for r in rows), 2),
            "incentivized_count": sum(1 for r in rows if r["incentivized"])}


def _order_row(order, market, programs, book):
    ticker = order.get("ticker")
    side = (order.get("side") or "").lower()
    action = (order.get("action") or "").lower()
    price = dollars_to_cents(order.get("yes_price_dollars") if side == "yes" else order.get("no_price_dollars"))
    remaining = to_number(order.get("remaining_count_fp")) or 0.0

    # "At top" is judged by action on the order's own outcome: a resting BUY is at the
    # top if it's at or above the best bid, a resting SELL if at or below the best ask.
    # (book_side is reported in unified-YES-book terms, so it's the wrong key here.)
    if action == "buy":
        best = dollars_to_cents(market.get("yes_bid_dollars" if side == "yes" else "no_bid_dollars"))
        at_top = price > 0 and price >= best
    else:
        best = dollars_to_cents(market.get("yes_ask_dollars" if side == "yes" else "no_ask_dollars"))
        at_top = price > 0 and price <= best

    # Size at our inside level: buy-yes/sell-no rest at the YES bid, buy-no/sell-yes at
    # the YES ask (unified YES book). "Only" means at top and essentially the whole level.
    at_yes_bid = (action == "buy" and side == "yes") or (action == "sell" and side == "no")
    level_size = to_number(market.get("yes_bid_size_fp" if at_yes_bid else "yes_ask_size_fp"))
    only = bool(at_top and level_size is not None and remaining > 0
                and (level_size - remaining) <= max(1.0, 0.02 * remaining))

    program = programs.get(ticker)
    reward_daily = None
    if program:
        try:
            reward_daily = estimated_daily_reward(action, side, order, remaining, program, book(ticker))
        except Exception:
            reward_daily = None

    return {
        "order_id": order.get("order_id"),
        "ticker": ticker,
        "event": market.get("event_ticker") or (ticker.rsplit("-", 1)[0] if ticker else ""),
        "title": market.get("title", ticker),
        "sub_title": market.get("yes_sub_title", ""),
        "side": side, "action": action, "book_side": (order.get("book_side") or "").lower(),
        "price": price, "best": best, "remaining": remaining, "level_size": level_size,
        "at_top": at_top, "only": only,
        "automated": (order.get("client_order_id") or "").startswith(AUTOMATED_ORDER_PREFIX),
        "reward_daily": reward_daily, "incentivized": program is not None,
        "queue_ahead": None, "status": market.get("status", ""),
    }

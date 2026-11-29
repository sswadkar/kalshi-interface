/* Manual trading view. Prices arrive in cents; account values in dollars. */
(() => {
  "use strict";
  const W = window.Workstation, {$, escape: e} = W;
  // One-click amounts are a per-browser preference, so they live in localStorage.
  const AMOUNTS_KEY = "workstation-quick-amounts", DEFAULT_AMOUNTS = [50, 150, 450], MAX_AMOUNTS = 6;
  const cleanAmounts = (list) => [...new Set(list.map(Number).filter((n) => Number.isSafeInteger(n) && n >= 1))].sort((a, b) => a - b).slice(0, MAX_AMOUNTS);
  let amounts = [...DEFAULT_AMOUNTS];
  try {
    const saved = cleanAmounts(JSON.parse(localStorage.getItem(AMOUNTS_KEY)) || []);
    if (saved.length) amounts = saved;
  } catch { /* Storage may be unavailable; the defaults still work. */ }
  let snapshot = {markets: [], positions: []}, resting = [], restingConnected = false;
  const quote = (value) => W.cents(Number(value) > 0 ? value : null);

  function quickButton(market, side, action, quantity) {
    const ticker = market.market_ticker, label = action === "buy" ? "Buy" : "Sell";
    const price = market[action === "buy" ? `${side}_ask` : `${side}_bid`];
    return `<button type="button" class="small ${action}" data-trade="${action}" data-side="${side}" data-ticker="${e(ticker)}" data-quantity="${quantity}"
      data-focus="${action}-${side}-${quantity}-${e(ticker)}" data-mutation data-unavailable="${!(Number(price) > 0)}"
      aria-label="${label} ${quantity} ${side.toUpperCase()} · ${e(ticker)}">${label} ${quantity}</button>`;
  }
  function sideCell(market, side) {
    const label = `${side.toUpperCase()} · bid / ask`;
    return `<td class="side-cell" data-label="${label}"><div class="quote">${quote(market[`${side}_bid`])}<span class="spread">/</span>${quote(market[`${side}_ask`])}</div>
      <div class="quick-grid">${amounts.map((n) => quickButton(market, side, "buy", n) + quickButton(market, side, "sell", n)).join("")}</div></td>`;
  }
  function renderMarkets() {
    const markets = snapshot.markets || [];
    $("marketCount").textContent = markets.length;
    W.render("markets", markets.length ? `<table><thead><tr><th>Market</th><th>YES · bid / ask</th><th>NO · bid / ask</th></tr></thead><tbody>${markets.map((market) => {
      const ticker = market.market_ticker;
      const remove = market.added ? `<button type="button" class="quiet small remove-market" data-remove-market="${e(ticker)}" data-focus="remove-${e(ticker)}" data-mutation aria-label="Remove ${e(ticker)} from the live trader">Remove</button>` : "";
      return `<tr><td class="market-name"><strong>${e(market.team || ticker)}</strong><span class="ticker mono">${e(ticker)}</span>${remove}</td>${sideCell(market, "yes")}${sideCell(market, "no")}</tr>`;
    }).join("")}</tbody></table>` : W.empty("No markets yet", snapshot.event_ticker || (snapshot.added_markets || []).length ? "Market data will appear once the exchange responds." : "Add a market by ticker above, or set event_ticker in config.json."));
  }
  function renderAmounts() {
    $("amountList").innerHTML = amounts.map((n) => `<button type="button" class="small quiet chip" data-remove-amount="${n}" ${amounts.length === 1 ? "disabled title=\"Keep at least one amount\"" : ""} aria-label="Remove one-click amount ${n}">${n} <span aria-hidden="true">×</span></button>`).join("");
    $("amountForm").elements.amount.disabled = $("amountForm").querySelector("button").disabled = amounts.length >= MAX_AMOUNTS;
  }
  function setAmounts(next) {
    amounts = cleanAmounts(next);
    try { localStorage.setItem(AMOUNTS_KEY, JSON.stringify(amounts)); } catch { /* Kept for this page only. */ }
    renderAmounts(); renderMarkets();
  }
  function renderPositions() {
    const positions = (snapshot.positions || []).filter((position) => Number(position.net_yes_position) !== 0);
    $("positionCount").textContent = positions.length;
    W.render("positions", positions.length ? `<table><thead><tr><th>Market</th><th>Side</th><th>Contracts</th><th>Average price</th><th>Liquidation value</th><th>Fees paid</th><th>Action</th></tr></thead><tbody>${positions.map((position) => {
      const net = Number(position.net_yes_position), ticker = position.ticker;
      const available = (snapshot.markets || []).some((market) => market.market_ticker === ticker);
      return `<tr><td class="mono">${e(ticker)}</td><td>${net > 0 ? "YES" : "NO"}</td><td class="number">${Math.abs(net)}</td><td>${W.cents(position.avg_share_price)}</td><td>${W.money(position.liquidation_value)}</td><td>${W.money(position.fees_paid_dollars)}</td><td><button class="small sell" data-sell-all="${e(ticker)}" data-focus="close-${e(ticker)}" data-mutation data-unavailable="${!available}" title="${available ? "Sell the current holding using IOC" : "No manual quote available for this market"}">Sell all</button></td></tr>`;
    }).join("")}</tbody></table>` : W.empty("No open positions", "Current holdings will appear here."));
  }
  function renderResting() {
    $("restingCount").textContent = resting.length;
    W.render("restingOrders", resting.length ? `<table><thead><tr><th>Market / side</th><th>Price</th><th>Remaining</th><th>Queue</th><th>Action</th></tr></thead><tbody>${resting.map((order) => `<tr>
      <td><span class="mono">${e(order.ticker)}</span><span class="ticker">${e(order.action)} ${e(order.side)}</span></td><td>${W.cents(order.price)}</td><td>${e(order.remaining ?? "—")}</td><td>${e(order.queue_position ?? "—")}</td>
      <td><button class="small danger" data-cancel="${e(order.order_id)}" data-focus="cancel-${e(order.order_id)}" data-mutation data-unavailable="${!restingConnected}">Cancel</button></td></tr>`).join("")}</tbody></table>` : W.empty("No resting orders", "Orders resting at the exchange will appear here."));
  }
  async function refresh() {
    const data = await W.api("/api/status");
    if (W.state.busy) return;
    snapshot = data;
    W.mode(data.dry_run);
    W.account(data.user_info, data.last_pull);
    W.messages(data.messages);
    W.connection(true);
    renderMarkets(); renderPositions();
  }
  async function refreshResting() {
    const data = await W.api("/api/orders/resting");
    if (W.state.busy) return;
    resting = data.resting_orders || [];
    restingConnected = true;
    $("restingState").textContent = "Live cancellations";
    renderResting();
  }
  async function trade(action, side, ticker, quantity) {
    const result = await W.api(`/api/order/${action}`, "POST", {ticker, side, quantity});
    if (result.dry_run) W.notify(`Dry run: ${action.toUpperCase()} ${quantity} ${side.toUpperCase()} · ${ticker}. No order submitted.`);
    else W.notify(`Exchange response received for ${ticker}. Filled: ${result.fill_count ?? result.order?.fill_count ?? "see activity"}. Check positions and activity for the final result.`);
  }

  $("addMarketForm").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = event.target.elements.ticker, ticker = input.value.trim().toUpperCase();
    if (!ticker) return;
    W.action(async () => {
      await W.api("/api/markets", "POST", {ticker});
      input.value = "";
      W.notify(`Added ${ticker}. Its quotes appear with the next market poll.`);
    });
  });
  $("markets").addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-market]");
    if (!button) return;
    const ticker = button.dataset.removeMarket;
    const held = (snapshot.positions || []).find((position) => position.ticker === ticker && Number(position.net_yes_position) !== 0);
    W.action(async () => {
      if (held && !await W.confirm("Remove market?", `You hold ${Math.abs(held.net_yes_position)} ${held.net_yes_position > 0 ? "YES" : "NO"} contracts in ${ticker}.\nRemoving it hides the position here; it stays open on Kalshi.`, "Remove")) return;
      await W.api(`/api/markets/${encodeURIComponent(ticker)}`, "DELETE");
      W.notify(`Removed ${ticker} from the live trader.`);
    });
  });
  $("markets").addEventListener("click", (event) => {
    const button = event.target.closest("[data-trade]");
    if (!button) return;
    const {trade: action, side, ticker, quantity} = button.dataset;
    W.action(() => trade(action, side, ticker, Number(quantity)));
  });
  $("amountForm").addEventListener("submit", (event) => {
    event.preventDefault();
    const quantity = W.quantity(event.target.elements.amount);
    if (quantity === null) return;
    setAmounts([...amounts, quantity]);
    event.target.reset();
  });
  $("amountList").addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-amount]");
    if (button && amounts.length > 1) setAmounts(amounts.filter((n) => n !== Number(button.dataset.removeAmount)));
  });
  $("positions").addEventListener("click", (event) => {
    const button = event.target.closest("[data-sell-all]");
    if (!button) return;
    const position = snapshot.positions.find((item) => item.ticker === button.dataset.sellAll);
    if (position) W.action(() => trade("sell", position.net_yes_position > 0 ? "yes" : "no", position.ticker, Math.abs(position.net_yes_position)));
  });
  $("restingOrders").addEventListener("click", (event) => {
    const button = event.target.closest("[data-cancel]");
    if (!button || !restingConnected) return;
    const order = resting.find((item) => item.order_id === button.dataset.cancel);
    if (!order) return;
    W.action(async () => {
      if (!await W.confirm("Cancel resting order?", `${order.action} ${order.side} · ${order.ticker}\nRemaining: ${order.remaining ?? "unknown"}\nThis cancels an exchange order even when manual trading is in dry run.`, "Cancel order")) return;
      await W.api(`/api/orders/cancel/${encodeURIComponent(order.order_id)}`, "DELETE");
      W.notify("Cancellation response received. Refreshing resting orders.");
    });
  });
  renderAmounts();
  W.poll(refresh);
  W.poll(refreshResting, (error) => {
    restingConnected = false;
    $("restingState").textContent = "Updates unavailable · retrying";
    $("restingState").title = error.message;
    renderResting();
  });
})();

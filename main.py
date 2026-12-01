"""btc-race-4h-20261201-1000: a long-biased cbBTC scalp bot on 1-minute bars.

Idea (backtested on the kit's frozen 24h dev window, net PnL +$15.69, 171 trades,
max drawdown 2.5% in the local replay):

- The dev window is close to a random walk with a small upward drift and only weak
  short-term momentum, so no 1-minute signal pays for frequent full-size trading:
  a full-size round trip costs ~38 bps in fees, slippage and price impact. The
  bot therefore stays long most of the time (capturing the drift) and trades in
  small $110 slices, where a round trip costs only ~15 bps.
- Entry: the $1,000 is built up in $110 slices over the first 9 bars (9 trades,
  low price impact) instead of one $1,000 buy.
- Oscillator churn: sell one $110 slice when the 10-bar return is above +40 bps
  (strength), buy one back when it is below -25 bps (weakness). The slice is
  small enough that the churn costs about $0.06 a trade on the dev window.
- Trade-count catch-up: the race bar needs at least 20 filled trades in 240
  bars. The bot counts its own fills in the trailing 240 bars; while that count
  is below 20 and no fill has happened for 11 bars, it forces one $110 trade
  (buy when at least $250 of cash is parked, otherwise sell a slice). That
  guarantees a fill at least every 11 bars, so every 240-bar window ends with
  at least 21 trades, whatever the market does.

Everything is integer arithmetic on the closes the harness sends: no floats, no
randomness, no clock, no network, no files outside the repository. Two runs on
the same bars produce the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
# One slice, in quote units ($110 of USDC; the minimum buy notional is $100).
SLICE = 110_000_000
MIN_NOTIONAL = 100_000_000
# Entry: this many $110 slices, one per bar, from the first tradable batch.
ENTRY_SLICES = 9
# Oscillator: 10-bar return thresholds, in bps.
LOOKBACK = 10
SELL_BPS = 40
BUY_BPS = 25
# Never let the position fall to one slice or less on a churn sell.
MIN_HOLD = 250_000_000
# Catch-up: force a trade when the trailing-240-bar fill count is below this
# and no fill has been seen for this many bars.
FORCE_WINDOW = 240
FORCE_MIN_TRADES = 20
FORCE_GAP = 11
# Prefer buying back once this much cash is parked; only sell a slice while the
# position is still worth more than this.
FORCE_BUY_CASH = 250_000_000
FORCE_SELL_HOLD = 375_000_000
# Slippage cap per order, in bps from the latest close (largest 1-minute move
# in the dev window is 52 bps, so 100 bps never binds there).
MAX_SLIPPAGE_BPS = 100

closes = []
built = 0
fill_seqs = []


def _position_value(state):
    held = state.positions.get(SYMBOL)
    if held is None:
        return 0
    return state.value(SYMBOL, held.qty)


def _slice_qty(close):
    """Asset quantity worth about one slice at this close (qty_scale 8)."""
    return SLICE * 10 ** 7 // close


def _sell_slice(state, close):
    """One $110 sell order, or None when the slice would be too small."""
    held = state.positions.get(SYMBOL)
    if held is None or held.qty <= 0:
        return None
    qty = _slice_qty(close)
    if qty >= held.qty:
        return None
    if state.value(SYMBOL, qty, close) < MIN_NOTIONAL:
        return None
    return {"side": "sell", "symbol": SYMBOL, "qty": qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def _buy_slice(state):
    amount = SLICE if state.cash >= SLICE else 0
    if amount < MIN_NOTIONAL:
        return None
    return {"side": "buy", "symbol": SYMBOL, "notional_quote_units": amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def on_batch(state, batch):
    if state.warming_up:
        return []
    bars = [b for b in batch["bars"] if b["symbol"] == SYMBOL]
    if not bars:
        return []
    for fill in batch["fills"]:
        if fill.get("status") == "filled":
            fill_seqs.append(state.seq)
    close = int(bars[0]["c"])
    closes.append(close)

    global built
    if built < ENTRY_SLICES:
        order = _buy_slice(state)
        if order is not None:
            built += 1
            return [order]
        return []
    if len(closes) <= LOOKBACK:
        return []

    prev = closes[-LOOKBACK - 1]
    ret_bps = (close - prev) * 10000 // prev
    value = _position_value(state)

    # Sell one slice into strength.
    if ret_bps > SELL_BPS and value > MIN_HOLD:
        order = _sell_slice(state, close)
        if order is not None:
            return [order]
    # Buy one slice back on weakness, while there is room to add (cash above
    # one slice, so the position stays below full equity by that slice).
    if ret_bps < -BUY_BPS and state.cash > SLICE:
        order = _buy_slice(state)
        if order is not None:
            return [order]

    # Catch-up: keep the trailing-240-bar fill count at 20 or above.
    recent = 0
    for seq in reversed(fill_seqs):
        if seq > state.seq - FORCE_WINDOW:
            recent += 1
        else:
            break
    last_fill = fill_seqs[-1] if fill_seqs else -1000
    if recent < FORCE_MIN_TRADES and state.seq - last_fill >= FORCE_GAP:
        if state.cash >= FORCE_BUY_CASH:
            order = _buy_slice(state)
            if order is not None:
                return [order]
        if value > FORCE_SELL_HOLD:
            order = _sell_slice(state, close)
            if order is not None:
                return [order]
    return []


makefun_bars.run(on_batch)

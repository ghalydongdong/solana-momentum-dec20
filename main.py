#!/usr/bin/env python3
"""Hourly Solana momentum rotation with a cash gate.

Dev-window evidence (136 hourly bars in the kit dataset): equal-weight
buy-and-hold returned -8.51%. Ranking by trailing 12-bar return,
rebalancing every 12 bars into the top 3, returned +0.72% in the same
window before impact; ranking by 24-bar return rebalancing every 6 bars
returned -3.42%. This bot blends both ranks, rebalances every 12 bars,
holds at most 3 symbols, and stays in cash for any slot whose 24-bar
return is not positive, so a falling tape cannot force full exposure.
Deterministic: no clock, no randomness, ties break by symbol name.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOK_FAST = 12
LOOK_SLOW = 24
REBALANCE_EVERY = 12
TOP_N = 3
MAX_SLIPPAGE_BPS = 300

history = {}
next_rebalance = LOOK_SLOW
entering = None


def trailing_return(symbol, seq, look):
    closes = history.get(symbol, [])
    if seq < look or seq >= len(closes):
        return None
    now, then = closes[seq], closes[seq - look]
    if now is None or then is None or then == 0:
        return None
    return now / then - 1.0


def target(state, seq):
    scored = []
    for info in state.hello["symbols"]:
        symbol = info["symbol"]
        fast = trailing_return(symbol, seq, LOOK_FAST)
        slow = trailing_return(symbol, seq, LOOK_SLOW)
        if fast is None or slow is None:
            continue
        if slow <= 0:
            continue
        scored.append((-(fast + slow), symbol))
    scored.sort()
    return [symbol for _, symbol in scored[:TOP_N]]


def buys(state, symbols):
    held = set(state.positions)
    coming = [s for s in symbols if s not in held and state.close(s) is not None]
    room = TOP_N - len(held)
    coming = coming[: max(room, 0)]
    if not coming or state.cash <= 0:
        return []
    caps = state.hello["caps"]
    fees = state.hello["fees"]
    even = state.cash // len(coming)
    by_weight = caps["max_weight_bps"] * state.equity // 10000
    slice_ = min(even, by_weight)
    if slice_ <= 0 or slice_ < int(fees["min_notional_quote_units"]):
        return []
    return [
        {
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": slice_,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }
        for symbol in coming
    ]


def on_batch(state, batch):
    global next_rebalance, entering
    for info in state.hello["symbols"]:
        symbol = info["symbol"]
        history.setdefault(symbol, []).append(state.close(symbol))
    if entering is not None:
        orders = buys(state, entering)
        entering = None
        return orders
    if batch["seq"] < next_rebalance or state.warming_up:
        return []
    next_rebalance = batch["seq"] + REBALANCE_EVERY
    want = target(state, batch["seq"])
    sells = [
        {
            "side": "sell",
            "symbol": symbol,
            "qty": position.qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }
        for symbol, position in sorted(state.positions.items())
        if symbol not in want
    ]
    if not sells:
        return buys(state, want)
    entering = want
    return sells


if __name__ == "__main__":
    makefun_bars.run(on_batch)

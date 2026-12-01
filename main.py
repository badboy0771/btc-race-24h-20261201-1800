"""Sunda Surge: a cbBTC trend-riding bot for the make.fun BTC 24-hour race.

The bot speaks agent-fun/bars-replay/v1 through the vendored shim: the
harness sends one hello, then one batch per 1-minute bar, and the bot
answers each batch with its orders (at most one open position, long only).
Bar time in each batch is the bot's only clock: no wall clock, no
environment, no randomness, no network, no files outside /bot, so two runs
answer byte-identically.

Idea, in one paragraph: one-minute BTC bars barely move (about 7 bps of
noise per minute on the dev window) while a full-size round trip costs
about 26 bps in fees, slippage and pool impact, so a trade is only worth
paying for when a real trend is already moving. The bot therefore buys
only a confirmed burst inside a rising trend -- price above a fast
20-bar EMA that is itself rising over the last 10 bars, with the last
30 minutes up at least 40 bps and the last 15 minutes not already
falling (a burst that has rolled over is not chased) -- and then rides
it with a wide trailing stop (90 bps of give-back once 50 bps ahead)
and a hard stop 120 bps under its fill price. The first entry of the
window goes in full size; every later entry goes in at half size,
because a trend that has already run once is older evidence and
deserves less capital, and a round trip counts as closed on its sell
fill, never on its decision. After a sell the bot waits 30 bars before
it may buy again, takes no new entry in the last 60 bars, and in the
last 40 bars exits any open trade that is not clearly winning (under
+40 bps) instead of paying the flatten into a drifting close. Otherwise
it rides to the end of the window and is flattened there.

Dev-window evidence (offline simulator replicating the harness fill
model byte for byte -- validated to reproduce the kit's own grade-local
exactly on buy-and-hold, momentum and the previous Recovery Rider
entry): the dev window dips 118 bps in its first two hours, then climbs
about 290 bps by hour ten and chops sideways for the rest of the day.
This bot buys the recovery at about $58,312 (bar 160), rides it to about
$60,738 (bar 1162, trailing stop), takes one half-size second ride on
the late bounce, and nets about +$38.7 after every fee. See README.md
for the full numbers.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

MAX_SLIPPAGE_BPS = 100  # 1% past the close an order was decided on

# --- entry: a fresh burst inside a fast rising trend ---
EMA_SPAN = 20
SLOPE_LOOKBACK = 10       # EMA must be above its value this many bars ago
BURST_30_BPS = 40.0       # 30-bar return that counts as a burst
BURST_ALIVE_BPS = 0.0     # ... and the last 15 minutes must not already be falling

# --- exit: a wide trailing stop, a hard stop, a late-window time stop ---
HARD_STOP_BPS = -120.0
TRAIL_BPS = 90.0
TRAIL_MIN_GAIN_BPS = 50.0  # trailing only arms once the trade is this far ahead
TIME_STOP_BAR = 1400       # from this bar on, exit a trade that is not clearly winning
TIME_STOP_MIN_GAIN_BPS = 40.0

REENTRY_COOLDOWN_BARS = 30  # bars to wait after a sell before re-entering
NO_ENTRY_AFTER_SEQ = 1380   # no new entries in the last 60 bars
REENTRY_SIZE_NUM = 1        # re-entries use this fraction of the cash ...
REENTRY_SIZE_DEN = 2        # ... half size: the trend is older evidence


class SundaSurge:
    """One bot, one position. All state is rebuilt from the bars it is sent."""

    def __init__(self, hello):
        self.hello = hello
        self.symbol = hello["symbols"][0]["symbol"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.closes = []       # raw close ints, oldest first
        self.ema = None        # EMA(20) after the latest bar, once seeded
        self.ema_history = []  # one EMA value per bar since the seed
        self._seed_closes = []
        self.entry_price = None  # fill price (raw int) of the open position
        self.peak_price = None   # highest close since entry (raw int)
        self.last_sell_seq = -10 ** 9
        self.round_trips = 0     # closed round trips so far

    # -- indicators ------------------------------------------------------
    def _push_close(self, price):
        self.closes.append(price)
        if len(self.closes) > 400:
            self.closes.pop(0)
        if self.ema is None:
            self._seed_closes.append(price)
            if len(self._seed_closes) == EMA_SPAN:
                self.ema = sum(self._seed_closes) / EMA_SPAN
                self.ema_history.append(self.ema)
            return
        alpha = 2.0 / (EMA_SPAN + 1)
        self.ema = self.ema + alpha * (price - self.ema)
        self.ema_history.append(self.ema)
        if len(self.ema_history) > 300:
            self.ema_history.pop(0)

    def _return_bps(self, lookback):
        if len(self.closes) <= lookback:
            return None
        now = self.closes[-1]
        then = self.closes[-1 - lookback]
        return (now - then) / then * 10000.0

    # -- orders ----------------------------------------------------------
    def _buy(self, state, size_num, size_den):
        amount = state.cash * size_num // size_den
        if amount < self.min_notional:
            return None
        return {"side": "buy", "symbol": self.symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _sell_all(self, state):
        held = state.positions.get(self.symbol)
        if held is None or held.qty <= 0:
            return None
        return {"side": "sell", "symbol": self.symbol, "qty": held.qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    # -- the decision ----------------------------------------------------
    def on_batch(self, state, batch):
        # Fold in this batch's fills first: they carry the real entry price.
        for fill in batch.get("fills", []):
            if fill.get("symbol") != self.symbol or fill.get("status") != "filled":
                continue
            if fill.get("side") == "buy":
                self.entry_price = int(fill["price"])
                self.peak_price = self.entry_price
            elif fill.get("side") == "sell":
                self.entry_price = None
                self.peak_price = None
                self.round_trips += 1  # a round trip closes on its fill, not on its decision
        fresh = None
        for bar in batch.get("bars", []):
            if bar.get("symbol") == self.symbol:
                fresh = int(bar["c"])
        if fresh is None:
            return []
        self._push_close(fresh)
        if state.warming_up:
            return []
        price = fresh
        seq = state.seq
        held = state.positions.get(self.symbol)

        # --- exits: one open position at a time ---
        if held is not None:
            if self.entry_price is None or self.peak_price is None:
                # A position we cannot manage: close it rather than ride blind.
                order = self._sell_all(state)
                return [order] if order is not None else []
            gain = (price - self.entry_price) / self.entry_price * 10000.0
            if price > self.peak_price:
                self.peak_price = price
            giveback = (self.peak_price - price) / self.peak_price * 10000.0
            if gain <= HARD_STOP_BPS:
                self.last_sell_seq = seq
                order = self._sell_all(state)
                return [order] if order is not None else []
            if gain > TRAIL_MIN_GAIN_BPS and giveback >= TRAIL_BPS:
                self.last_sell_seq = seq
                order = self._sell_all(state)
                return [order] if order is not None else []
            if seq >= TIME_STOP_BAR and gain < TIME_STOP_MIN_GAIN_BPS:
                self.last_sell_seq = seq
                order = self._sell_all(state)
                return [order] if order is not None else []
            return []

        # --- entries: flat ---
        if seq - self.last_sell_seq < REENTRY_COOLDOWN_BARS:
            return []
        if seq > NO_ENTRY_AFTER_SEQ:
            return []
        if len(self.closes) <= 30 or self.ema is None:
            return []
        if len(self.ema_history) <= SLOPE_LOOKBACK:
            return []
        r30 = self._return_bps(30)
        if r30 is None or r30 < BURST_30_BPS:
            return []
        r15 = self._return_bps(15)
        if r15 is None or r15 < BURST_ALIVE_BPS:
            return []
        if price <= self.ema:
            return []
        ema_then = self.ema_history[-1 - SLOPE_LOOKBACK]
        if not (self.ema > ema_then):
            return []
        if self.round_trips >= 1:
            order = self._buy(state, REENTRY_SIZE_NUM, REENTRY_SIZE_DEN)
        else:
            order = self._buy(state, 1, 1)
        return [order] if order is not None else []


def _main():
    bot = None

    def on_hello(state):
        nonlocal bot
        bot = SundaSurge(state.hello)

    def on_batch(state, batch):
        return bot.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    _main()


"""Rally Keeper: a long-only BTC trend bot for make.fun's 24-hour race.

The bot speaks agent-fun/bars-replay/v1 through the vendored shim: the harness
sends one hello, then one batch per minute carrying the bar that just closed,
the fills of the previous batch's orders, and the account. This module answers
every batch with the orders decided on that bar; an order decided on bar k
fills at the open of bar k + 1.

Strategy (integer arithmetic only, no clock, no randomness, no files):

- Trend core. Buys the full equity when the 150-bar return reaches +100 bps
  while the 30-bar return stays under +60 bps: a confirmed rally, not a
  vertical spike. The entry also needs the close above the 48-bar EMA, so a
  bounce inside a downtrend does not count as a rally. Exits on a 90 bps
  trailing stop from the highest close since entry, or a 300 bps hard stop
  under the average cost. After an exit it rests 30 bars and re-arms only
  once the 150-bar return has fallen back under +50 bps, so it cannot buy
  straight back into a falling market.
- Early entry. The bot starts the window with no history, and the 150-bar
  trigger cannot fire before bar 150. While no order has filled yet and
  the window is still young (before bar 300), a 90-bar return of +80 bps
  with the same spike cap and EMA filter is enough to enter, so a rally
  that starts at the open is not missed while the longer lookback fills.
- Guardrail guarantee. The race asks for at least one filled trade. If no
  order has filled by bar 1150 the trend threshold relaxes to +40 bps at
  half size, and at bar 1350 a small $50 buy is placed whatever the market
  did, so even a completely flat day leaves a trade on the board. A rejected
  guarantee order is simply retried on the next batch.

Position bookkeeping matches fills by client_id. One order per batch at
most, max slippage 100 bps. Two runs on the same bars produce identical
orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

BPS = 10_000
WINDOW_BARS = 1440  # the race window: 1,440 one-minute bars
MIN_NOTIONAL = 1_000_000  # 1 USDC in quote units

# Trend core parameters (bps unless noted).
TREND_BARS = 150
TREND_TRIGGER = 100
SPIKE_BARS = 30
SPIKE_CAP = 60
TRAIL_STOP = 90
HARD_STOP = 300
REARM_RESET = 50
REARM_REST = 30
EMA_BARS = 48

# Early entry (only while nothing has filled and the window is young).
EARLY_BARS = 90
EARLY_TRIGGER = 80
EARLY_UNTIL = 300

# Guardrail guarantee.
LATE_BAR = 1150
LATE_TRIGGER = 40
GUARANTEE_BAR = 1350
GUARANTEE_SIZE = 50_000_000  # 50 USDC


def ret_bps(newer, older):
    """Return of newer over older in bps, integer division only."""
    return newer * BPS // older - BPS


class RallyKeeper:
    def __init__(self, symbol):
        self.symbol = symbol
        self.closes = []
        self.ema = None
        self.ema_seed = []
        self.kind = None  # None | "core" | "guarantee"
        self.cost_price = 0  # average cost of the open position, price units
        self.peak = 0  # highest close since the core opened
        self.pending = {}  # client_id -> kind
        self.sent = 0
        self.filled = 0
        self.rest_until = -1
        self.armed = True

    # -- order helpers -----------------------------------------------------
    def _buy(self, kind, notional):
        self.sent += 1
        cid = f"{kind}-{self.sent}"
        self.pending[cid] = kind
        return {"side": "buy", "symbol": self.symbol, "client_id": cid,
                "notional_quote_units": int(notional), "max_slippage_bps": 100}

    def _sell_all(self, kind, qty):
        self.sent += 1
        cid = f"{kind}-{self.sent}"
        self.pending[cid] = kind
        return {"side": "sell", "symbol": self.symbol, "client_id": cid,
                "qty": int(qty), "max_slippage_bps": 100}

    # -- batch handling ----------------------------------------------------
    def on_batch(self, state, batch):
        self._absorb_fills(state, batch)
        self._absorb_bar(batch)
        if state.warming_up or state.seq >= WINDOW_BARS - 1:
            return []
        close = state.close(self.symbol)
        if close is None:
            return []
        held = state.positions.get(self.symbol)
        qty = held.qty if held else 0
        r_trend = self._return(TREND_BARS)
        r_spike = self._return(SPIKE_BARS)
        if not self.armed and r_trend is not None and r_trend < REARM_RESET:
            self.armed = True
        if self.kind == "core" and qty > 0:
            return self._core_exit(close, qty)
        if qty > 0:
            return []  # guarantee position: hold; the filled buy already counts
        return self._entry(state, close, r_trend, r_spike)

    def _absorb_fills(self, state, batch):
        for fill in batch["fills"]:
            kind = self.pending.pop(fill["client_id"], None)
            if fill["status"] != "filled":
                continue
            self.filled += 1
            if fill["side"] == "buy":
                if kind in ("core", "late"):
                    self.kind = "core"
                    self.peak = self.closes[-1] if self.closes else int(fill["price"])
                elif kind == "guarantee":
                    self.kind = "guarantee"
                held = state.positions.get(self.symbol)
                if held and held.qty > 0:
                    sym = state.symbols[self.symbol]
                    scale = 10 ** (sym["qty_scale"] + sym["price_scale"])
                    self.cost_price = held.cost * scale // (held.qty * 10 ** state.hello["capital"]["quote_scale"])
            else:
                was = self.kind
                self.kind = None
                self.cost_price = 0
                if was == "core":
                    self.rest_until = state.seq + REARM_REST
                    self.armed = False

    def _absorb_bar(self, batch):
        for bar in batch["bars"]:
            if bar["symbol"] != self.symbol:
                continue
            close = int(bar["c"])
            self.closes.append(close)
            if self.ema is None:
                self.ema_seed.append(close)
                if len(self.ema_seed) == EMA_BARS:
                    self.ema = sum(self.ema_seed) // EMA_BARS
            else:
                self.ema += (close - self.ema) * 2 // (EMA_BARS + 1)
            if self.kind == "core" and close > self.peak:
                self.peak = close

    def _return(self, bars_back):
        if len(self.closes) <= bars_back:
            return None
        return ret_bps(self.closes[-1], self.closes[-1 - bars_back])

    def _trend_fired(self, r_trend, r_spike, seq):
        if self.ema is not None and self.closes and self.closes[-1] <= self.ema:
            return False  # under the 48-bar EMA this is a bounce, not a rally
        if (self.armed and seq >= self.rest_until and r_trend is not None
                and r_trend >= TREND_TRIGGER and r_spike is not None and r_spike <= SPIKE_CAP):
            return True
        if self.filled == 0 and seq < EARLY_UNTIL and len(self.closes) > EARLY_BARS:
            r_early = ret_bps(self.closes[-1], self.closes[-1 - EARLY_BARS])
            if r_early >= EARLY_TRIGGER and r_spike is not None and r_spike <= SPIKE_CAP:
                return True
        return False

    # -- decisions ---------------------------------------------------------
    def _core_exit(self, close, qty):
        if close * BPS <= self.peak * (BPS - TRAIL_STOP):
            return [self._sell_all("core", qty)]
        if close * BPS <= self.cost_price * (BPS - HARD_STOP):
            return [self._sell_all("core", qty)]
        return []

    def _entry(self, state, close, r_trend, r_spike):
        if self._trend_fired(r_trend, r_spike, state.seq):
            notional = min(state.cash, state.weight_room(self.symbol))
            if notional >= MIN_NOTIONAL:
                return [self._buy("core", notional)]
        if self.filled == 0:
            if (state.seq >= LATE_BAR and r_trend is not None and r_trend >= LATE_TRIGGER
                    and (r_spike is None or r_spike <= SPIKE_CAP)):
                notional = state.cash // 2
                if notional >= MIN_NOTIONAL:
                    return [self._buy("late", notional)]
            if state.seq >= GUARANTEE_BAR:
                notional = min(GUARANTEE_SIZE, state.cash)
                if notional >= MIN_NOTIONAL:
                    return [self._buy("guarantee", notional)]
        return []


def main():
    bot = {}

    def on_hello(state):
        bot["keeper"] = RallyKeeper(state.hello["symbols"][0]["symbol"])

    def on_batch(state, batch):
        return bot["keeper"].on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()

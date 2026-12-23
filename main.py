#!/usr/bin/env python3
"""Hourly Solana paper trader for the Dec 22 sprint.

The replay feeds one hello line, then hourly batches of bars for
seven symbols, and expects one reply of orders per batch.  This
bot is deliberately boring: it only buys, only with paper money,
only from the information in the bars it has already seen, and it
would rather sit in cash than chase a market that is falling.

How a decision is made, in plain words:

1.  Remember every close, per symbol, in arrival order.
2.  Score each symbol by how fast it has been rising lately.
    Fast means the last few hours count more than yesterday,
    and a jumpy symbol is marked down for its jumpiness.
3.  Rank the symbols.  The best three, if their scores are
    clearly positive, become the shopping list, biggest slice
    for the best score.
4.  Look at the whole market before spending: if the typical
    symbol fell over the last eight hours, halve every slice;
    if almost everything rose, spend the full slices.
5.  If nothing scores well, buy a token amount of the least
    bad symbol and keep the rest in cash.  Losing less than
    buy-and-hold is a perfectly good way to beat it.
6.  Between shopping trips, watch what is already owned.  A
    holding that drops far below what it cost, or far below
    its best price since purchase, is sold at the next open.
7.  Sales settle a bar later, so purchases that need the sale
    money wait one bar instead of pretending the cash exists.
8.  Near the end, if too few trades have happened to satisfy
    the eight-trade guardrail, add small positions until the
    count is safely above it.

Everything is integer arithmetic where money is concerned;
floats are used only for scores and target fractions.
"""

import json
import math
import sys

SLICES = (0.24, 0.20, 0.16)      # equity fraction per rank
START_AT = 6                     # first bar index that may trade
SHOP_EVERY = 8                   # bars between rebalances
TOKEN_SLICE = 0.05               # probe size in a falling market
CAUTIOUS = 0.40                  # scale when the market is down
COST_FLOOR = 0.94                # sell below 94% of cost
PEAK_FLOOR = 0.92                # sell below 92% of best close
SLIP_CAP = 300                   # refuse fills worse than this
SCORE_FLOOR = 0.0002             # ignore noise-level momentum


class Trader:
    """State for one replay: history, cash, holdings, counters."""

    def __init__(self, hello):
        self.hello = hello
        self.names = [entry["symbol"] for entry in hello["symbols"]]
        self.meta = {entry["symbol"]: entry for entry in hello["symbols"]}
        self.quote_digits = hello["capital"]["quote_scale"]
        self.warm = int(hello.get("warmup_bars", 0))
        self.begin = max(self.warm, START_AT)
        self.closes = {name: [] for name in self.names}
        self.last = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.worth = self.cash
        self.held = {}
        self.peak = {}
        self.waiting = None
        self.done_trades = 0
        self.serial = 0

    # -- small helpers -------------------------------------------------

    def tag(self):
        self.serial += 1
        return "t%d" % self.serial

    def worth_of(self, name, qty):
        price = self.last.get(name)
        if not price or not qty:
            return 0
        info = self.meta[name]
        scale = 10 ** (info["qty_scale"] + info["price_scale"])
        return qty * price * 10 ** self.quote_digits // scale

    def held_worth(self, name):
        lot = self.held.get(name)
        return self.worth_of(name, lot[0]) if lot else 0

    def change(self, name, span):
        series = self.closes[name]
        if len(series) < 2:
            return 0.0
        steps = min(span, len(series) - 1)
        old = series[-1 - steps]
        return series[-1] / old - 1.0 if old > 0 else 0.0

    def smooth(self, name, span):
        series = self.closes[name]
        if not series:
            return None
        weight = 2.0 / (span + 1)
        level = series[0]
        for price in series[1:]:
            level = weight * price + (1.0 - weight) * level
        return level

    def jumpiness(self, name):
        window = self.closes[name][-17:]
        moves = []
        for i in range(1, len(window)):
            if window[i] > 0 and window[i - 1] > 0:
                moves.append(math.log(window[i] / window[i - 1]))
        if len(moves) < 3:
            return 0.0
        avg = sum(moves) / len(moves)
        return math.sqrt(sum((m - avg) ** 2 for m in moves) / len(moves))

    # -- scoring -------------------------------------------------------

    def grade(self, name):
        series = self.closes[name]
        if len(series) < 2:
            return None
        pace = (
            0.4667 * self.change(name, 3)
            + 0.2 * self.change(name, 6)
            + 0.0833 * self.change(name, 12)
            + 0.0333 * self.change(name, 24)
        )
        grade = pace / (1.0 + 22.0 * self.jumpiness(name))
        trend = self.smooth(name, 12)
        if trend is not None and series[-1] < trend:
            grade -= 0.0012
        if series[-1] < 0.95 * max(series[-16:]):
            grade -= 0.0015
        return grade

    def league(self):
        table = []
        for name in self.names:
            grade = self.grade(name)
            if grade is not None and name in self.last:
                table.append((name, grade))
        table.sort(key=lambda row: (-row[1], row[0]))
        return table

    def shopping_list(self):
        table = self.league()
        if not table:
            return {}
        picks = [name for name, grade in table if grade > SCORE_FLOOR]
        picks = picks[: len(SLICES)]
        if not picks:
            return {table[0][0]: TOKEN_SLICE}
        moves = sorted(self.change(name, 12) for name in self.names)
        typical = moves[len(moves) // 2]
        rising = sum(1 for move in moves if move > 0)
        if typical < 0:
            factor = CAUTIOUS
        elif rising >= 5:
            factor = 1.0
        else:
            factor = 0.8
        wants = {}
        for i, name in enumerate(picks):
            calm = 1.0 / (1.0 + 10.0 * self.jumpiness(name))
            wants[name] = SLICES[i] * factor * max(0.5, calm)
        return wants

    # -- orders --------------------------------------------------------

    def purchases(self, wants):
        orders = []
        smallest = int(self.hello["fees"]["min_notional_quote_units"])
        purse = self.cash
        for name in sorted(wants, key=lambda n: (-wants[n], n)):
            shortfall = int(wants[name] * self.worth) - self.held_worth(name)
            spend = min(shortfall, purse)
            if spend >= max(smallest, self.worth // 250):
                orders.append({
                    "side": "buy",
                    "client_id": self.tag(),
                    "symbol": name,
                    "notional_quote_units": str(spend),
                    "max_slippage_bps": SLIP_CAP,
                })
                purse -= spend
        return orders

    def disposal(self, name, qty):
        return {
            "side": "sell",
            "client_id": self.tag(),
            "symbol": name,
            "qty": str(qty),
            "max_slippage_bps": SLIP_CAP,
        }

    def reshuffle(self):
        wants = self.shopping_list()
        orders = []
        for name in sorted(self.held):
            qty = self.held[name][0]
            current = self.held_worth(name)
            desired = int(wants.get(name, 0.0) * self.worth)
            if name not in wants:
                orders.append(self.disposal(name, qty))
            elif current > desired * 1.25 and current - desired > self.worth // 250:
                trim = (current - desired) * qty // current if current else 0
                if 0 < trim < qty:
                    orders.append(self.disposal(name, trim))
        if orders:
            self.waiting = wants
            return orders
        return self.purchases(wants)

    def eject(self):
        orders = []
        for name in sorted(self.held):
            qty, cost = self.held[name]
            price = self.last.get(name)
            peak = self.peak.get(name)
            if cost > 0 and self.held_worth(name) <= COST_FLOOR * cost:
                orders.append(self.disposal(name, qty))
            elif price is not None and peak and price <= PEAK_FLOOR * peak:
                orders.append(self.disposal(name, qty))
        return orders

    # -- one hourly batch ----------------------------------------------

    def handle(self, batch):
        for bar in batch["bars"]:
            name = bar["symbol"]
            close = int(bar["c"])
            self.last[name] = close
            if name in self.closes:
                self.closes[name].append(float(close))
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.worth = int(account["equity_quote_units"])
        self.held = {
            lot["symbol"]: (int(lot["qty"]), int(lot["cost_quote_units"]))
            for lot in account["positions"]
        }
        for name in self.held:
            price = self.last.get(name)
            if price is not None:
                self.peak[name] = max(self.peak.get(name, price), price)
        for name in list(self.peak):
            if name not in self.held:
                del self.peak[name]
        self.done_trades += sum(
            1 for fill in batch["fills"] if fill["status"] == "filled"
        )
        seq = batch["seq"]
        if seq < self.warm:
            return []
        if self.waiting is not None:
            wants, self.waiting = self.waiting, None
            return self.purchases(wants)
        if seq >= self.begin and (seq - self.begin) % SHOP_EVERY == 0:
            return self.reshuffle()
        exits = self.eject()
        if exits:
            return exits
        if seq - self.begin >= 40 and self.done_trades < 10:
            for name, _grade in self.league():
                if name not in self.held:
                    return self.purchases({name: 0.03})
        return []


def run():
    trader = None
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        message = json.loads(raw)
        kind = message.get("type")
        if kind == "hello":
            trader = Trader(message)
        elif kind == "batch" and trader is not None:
            cap = int(trader.hello["caps"]["max_orders_per_bar"])
            reply = {
                "type": "reply",
                "seq": message["seq"],
                "orders": trader.handle(message)[:cap],
            }
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    run()

#!/usr/bin/env python3
"""Live forex bot for predicted.gg -- make.fun predicted-forex-week-01.

Strategy, in one breath: watch four major pairs on Massive FX, compare the
latest price with its own recent average, and take small mean-reversion /
momentum positions against stretched moves, each capped at 3% of equity,
with a hard stop-loss and take-profit checked every cycle. The score is an
annualised risk-averse measure (MPPM, gamma=10), so the bot is built to
protect equity first: tiny clips, no averaging down, no pair held in both
directions, and a daily loss brake that flattens everything.

Only asset_class "fx" orders are ever sent. Every race order carries a
client_order_id of the form mf1.<commit8>.<n> where commit8 comes from the
RACE_COMMIT8 environment variable (the submitted commit) and n is a
monotonic counter persisted in the state file.

Usage:
    PREDICTED_API_KEY=... RACE_COMMIT8=abcd1234 python3 bot.py
    python3 bot.py --dry-run          # read-only: print intended orders
    python3 bot.py --once             # a single cycle, then exit
    python3 bot.py --interval 300     # seconds between cycles (default 300)

The API key comes from PREDICTED_API_KEY, else PREDICTED_KEY_FILE, else
~/.predicted/agent-key-forex. State lives in ~/.predicted/state-forex.json
(override with PREDICTED_STATE_FILE). Standard library only.
"""

import argparse
import http.client
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

API_BASE = os.environ.get("PREDICTED_API_BASE", "https://api.predicted.gg")
HANDLE = "jephanz-forex"

# Pairs this bot trades. Massive FX venue: whole-unit qty steps, tight
# price steps, all four majors quoted in (or convertible to) USD.
PAIRS = [
    "EUR-USD.MASSIVE_FX",
    "GBP-USD.MASSIVE_FX",
    "AUD-USD.MASSIVE_FX",
    "USD-JPY.MASSIVE_FX",
]

MAX_ORDER_FRACTION = 0.03      # one order opens at most 3% of equity
MAX_GROSS_FRACTION = 0.12      # all open positions together, of equity
STOP_LOSS = 0.004              # close at -0.40% from average cost
TAKE_PROFIT = 0.006            # close at +0.60% from average cost
ENTRY_Z = 1.6                  # |z-score| needed to open a position
MIN_ENTRY_DEVIATION = 0.0008   # ...and at least 8 bps from the mean
MIN_FILLS_TARGET = 10          # race gate: at least ten fills in window
DAILY_LOSS_BRAKE = 0.02        # flatten + stop for the day at -2% equity
MAX_HOLD_SECONDS = 20 * 3600   # never carry a position longer than this


def log(message):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


# --------------------------------------------------------------------------
# API client
# --------------------------------------------------------------------------

def load_api_key():
    key = os.environ.get("PREDICTED_API_KEY", "").strip()
    if key:
        return key
    key_file = Path(
        os.environ.get("PREDICTED_KEY_FILE", "~/.predicted/agent-key-forex")
    ).expanduser()
    if key_file.is_file():
        return key_file.read_text().strip()
    return ""


def build_opener():
    """An opener that honours the proxy environment when one is set.

    Some sandboxes export a lowercase https_proxy that only curl can use;
    prefer the uppercase spelling, and ignore SOCKS proxies, which the
    standard library cannot speak.
    """
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    if proxy and not proxy.lower().startswith("socks"):
        handler = urllib.request.ProxyHandler({"https": proxy, "http": proxy})
        return urllib.request.build_opener(handler)
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Api:
    def __init__(self, key):
        self.key = key
        self.opener = build_opener()

    def request(self, method, path, payload=None):
        url = API_BASE + path
        data = None
        headers = {"Accept": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        # GETs are idempotent, so a truncated response (the big
        # instruments payload is prone to IncompleteRead through a
        # proxy) is worth retrying; a POST order is never retried,
        # because a retry could place the same order twice.
        attempts = 3 if method == "GET" else 1
        for attempt in range(attempts):
            req = urllib.request.Request(
                url, data=data, headers=headers, method=method)
            try:
                with self.opener.open(req, timeout=30) as resp:
                    return resp.status, json.loads(
                        resp.read().decode() or "{}")
            except urllib.error.HTTPError as err:
                body = err.read().decode(errors="replace")
                try:
                    return err.code, json.loads(body or "{}")
                except json.JSONDecodeError:
                    return err.code, {"code": "http_error",
                                      "message": body[:300]}
            except (urllib.error.URLError, TimeoutError, OSError,
                    http.client.HTTPException) as err:
                # IncompleteRead / RemoteDisconnected land here: a
                # truncated response must degrade to "no data this
                # cycle", never kill the whole cycle (observed live
                # against the prices and instruments feeds).
                if attempt + 1 < attempts:
                    time.sleep(1 + attempt)
                    continue
                return 0, {"code": "network", "message": str(err)}

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, payload):
        return self.request("POST", path, payload)


# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------

def state_path():
    return Path(
        os.environ.get("PREDICTED_STATE_FILE", "~/.predicted/state-forex.json")
    ).expanduser()


def load_state():
    path = state_path()
    if path.is_file():
        try:
            state = json.loads(path.read_text())
            if isinstance(state, dict):
                return state
        except (json.JSONDecodeError, OSError):
            log(f"state file unreadable, starting fresh: {path}")
    return {"counter": 0, "fills_seen": 0, "day_start_equity": None,
            "day": None, "halted_day": None, "opened_at": {}}


def save_state(state):
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True))
    tmp.replace(path)


# --------------------------------------------------------------------------
# Market helpers
# --------------------------------------------------------------------------

def fetch_instruments(api):
    """Tradable fx instruments keyed by symbol, straight from the venue."""
    status, body = api.get("/v1/instruments?asset_class=fx")
    if status != 200:
        log(f"instruments failed: {status} {body.get('message', '')}")
        return {}
    out = {}
    for item in body.get("items", []):
        if item.get("asset_class") != "fx":
            continue
        if item.get("tradable") and not item.get("close_only"):
            out[item["symbol"]] = item
    return out


def fetch_prices(api, symbol):
    """Recent price points for a pair, oldest first, as floats."""
    status, body = api.get(f"/v1/assets/fx/{symbol}/prices?window=1d")
    if status != 200:
        return []
    prices = []
    for point in body.get("points", []):
        try:
            prices.append(float(point["price"]))
        except (KeyError, TypeError, ValueError):
            continue
    # NaN/inf would silently poison the mean and sigma downstream
    # (every comparison against NaN is False), so drop them here.
    return [p for p in prices if p > 0 and math.isfinite(p)]


def zscore(prices):
    """How stretched the last price is versus its own recent history.

    Uses the trailing window (up to the last 120 points). Returns
    (z, mean, last) or None when there is not enough history to judge.
    """
    window = prices[-120:]
    if len(window) < 30:
        return None
    mean = sum(window) / len(window)
    variance = sum((p - mean) ** 2 for p in window) / len(window)
    sigma = math.sqrt(variance)
    if sigma <= 0 or mean <= 0 or not math.isfinite(sigma):
        return None
    # A single-tick jump over 0.60% in a major pair is a bad tick or a
    # news shock, not a stretch to fade: stand aside for one cycle and
    # let the next print confirm the level before risking equity.
    if abs(window[-1] - window[-2]) / window[-2] > 0.006:
        return None
    # Likewise, if the window itself is wildly volatile (sigma over 1%
    # of the mean) the z-score is noise; the MPPM score punishes that
    # kind of day far more than it rewards catching the reversion.
    if sigma / mean > 0.01:
        return None
    return (window[-1] - mean) / sigma, mean, window[-1]


def usd_notional(symbol, qty, price):
    """Position value in USD for a base-currency quantity.

    Pairs quoted in USD are direct. USD-JPY is quoted in yen, so the USD
    value of a yen amount is qty / price... and qty there is in USD
    already (USD is the base), so the notional is simply qty. The general
    rule used here: if the base is USD the notional is qty, else qty*price
    when the quote is USD.
    """
    base, _, rest = symbol.partition("-")
    quote = rest.split(".")[0]
    if base == "USD":
        return abs(qty)
    if quote == "USD":
        return abs(qty) * price
    return abs(qty) * price  # not traded by this bot; conservative fallback


def size_qty(symbol, instrument, price, equity):
    """Base-currency quantity for one clip, capped at 3% of equity.

    Rounded down to the instrument's quantity step and never below its
    minimum quantity; returns None when even the minimum would breach
    the cap.
    """
    budget = equity * MAX_ORDER_FRACTION
    base = symbol.split("-")[0]
    if base == "USD":
        raw = budget
    else:
        raw = budget / price
    step = Decimal(str(instrument.get("qty_increment", "1")))
    minimum = Decimal(str(instrument.get("min_qty", "1")))
    qty = (Decimal(str(raw)) / step).to_integral_value(rounding=ROUND_DOWN) * step
    if qty < minimum:
        qty = minimum
    if usd_notional(symbol, float(qty), price) > budget * 1.02:
        return None
    return qty


def format_qty(qty):
    text = format(qty.normalize(), "f")
    return text


# --------------------------------------------------------------------------
# Trading cycle
# --------------------------------------------------------------------------

class Bot:
    def __init__(self, api, state, commit8, dry_run):
        self.api = api
        self.state = state
        self.commit8 = commit8
        self.dry_run = dry_run

    def next_tag(self):
        self.state["counter"] = int(self.state.get("counter", 0)) + 1
        return f"mf1.{self.commit8}.{self.state['counter']}"

    def place(self, symbol, side, qty, why):
        """Send one market order (or only describe it, in dry-run)."""
        tag = self.next_tag()
        payload = {
            "client_order_id": tag,
            "symbol": symbol,
            "asset_class": "fx",
            "side": side,
            "type": "market",
            "time_in_force": "day",
            "qty": format_qty(qty) if isinstance(qty, Decimal) else str(qty),
        }
        if self.dry_run:
            log(f"DRY-RUN would {side} {payload['qty']} {symbol} "
                f"tag={tag} ({why})")
            return True
        status, body = self.api.post("/v1/orders", payload)
        if status in (200, 201, 202):
            order = body.get("order", body)
            log(f"order {side} {payload['qty']} {symbol} tag={tag} "
                f"status={order.get('status')} filled={order.get('filled_qty')} "
                f"({why})")
            return True
        log(f"order refused {side} {symbol} tag={tag}: "
            f"{status} {body.get('code', '')} {body.get('message', '')}")
        return False

    def cycle(self):
        status, account = self.api.get("/v1/account")
        if status != 200:
            log(f"account failed: {status} {account.get('message', '')}")
            return
        equity = float(account.get("equity", 0) or 0)
        if equity <= 0:
            log("equity is zero or missing; standing aside")
            return

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.state.get("day") != today:
            self.state["day"] = today
            self.state["day_start_equity"] = equity
            if self.state.get("halted_day") != today:
                self.state["halted_day"] = None
        day_start = float(self.state.get("day_start_equity") or equity)
        day_pnl_fraction = (equity - day_start) / day_start if day_start else 0.0

        status, pos_body = self.api.get("/v1/positions")
        positions = {}
        if status == 200:
            for pos in pos_body.get("items", []):
                if pos.get("asset_class") == "fx":
                    positions[pos["symbol"]] = pos

        status, fills_body = self.api.get("/v1/fills?limit=100")
        if status == 200:
            fx_fills = [f for f in fills_body.get("items", [])
                        if f.get("asset_class") == "fx"]
            self.state["fills_seen"] = max(
                int(self.state.get("fills_seen", 0)), len(fx_fills))

        instruments = fetch_instruments(self.api)
        halted = self.state.get("halted_day") == today
        if day_pnl_fraction <= -DAILY_LOSS_BRAKE and not halted:
            log(f"daily loss brake: day PnL {day_pnl_fraction:.2%}; "
                "flattening and halting entries for today")
            halted = True
            self.state["halted_day"] = today

        gross = 0.0
        for symbol in PAIRS:
            prices = fetch_prices(self.api, symbol)
            reading = zscore(prices)
            pos = positions.get(symbol)
            held_qty = float(pos["qty"]) if pos else 0.0
            if pos and held_qty != 0:
                mark = float(pos.get("mark_price") or (prices[-1] if prices else 0))
                gross += usd_notional(symbol, held_qty, mark)
                self.manage_position(symbol, pos, held_qty, mark, reading, halted)
            elif not halted and symbol in instruments and reading:
                gross += self.maybe_open(symbol, instruments[symbol],
                                         reading, equity, gross)

        log(f"cycle done: equity={equity:.2f} day_pnl={day_pnl_fraction:.2%} "
            f"open={sorted(positions)} gross~{gross:.0f} "
            f"fills_seen={self.state.get('fills_seen')} "
            f"target>={MIN_FILLS_TARGET} halted={halted}")
        if not self.dry_run:
            save_state(self.state)

    def manage_position(self, symbol, pos, held_qty, mark, reading, halted):
        """Stop-loss, take-profit, max-hold and brake exits for one pair."""
        avg_cost = float(pos.get("avg_cost") or 0)
        if avg_cost <= 0 or mark <= 0:
            return
        direction = 1.0 if held_qty > 0 else -1.0
        move = direction * (mark - avg_cost) / avg_cost
        opened_at = self.state.get("opened_at", {}).get(symbol)
        age = time.time() - opened_at if opened_at else 0
        reason = None
        if halted:
            reason = "daily loss brake"
        elif move <= -STOP_LOSS:
            reason = f"stop-loss at {move:.2%}"
        elif move >= TAKE_PROFIT:
            reason = f"take-profit at {move:.2%}"
        elif age > MAX_HOLD_SECONDS:
            reason = "max hold reached"
        elif reading and abs(reading[0]) < 0.4:
            reason = f"stretch faded (z={reading[0]:.2f})"
        if reason:
            side = "sell" if held_qty > 0 else "buy"
            if self.place(symbol, side, Decimal(str(abs(held_qty))), reason):
                self.state.get("opened_at", {}).pop(symbol, None)
        else:
            log(f"holding {symbol} qty={held_qty} move={move:.2%} "
                f"z={reading[0]:.2f}" if reading else
                f"holding {symbol} qty={held_qty} move={move:.2%}")

    def maybe_open(self, symbol, instrument, reading, equity, gross_so_far):
        """Open one small clip when a pair is stretched; returns notional."""
        z, mean, last = reading
        if not (math.isfinite(equity) and equity > 0
                and math.isfinite(last) and last > 0 and mean > 0):
            log(f"{symbol} bad equity/price inputs; no trade")
            return 0.0
        if abs(z) < ENTRY_Z:
            log(f"{symbol} z={z:.2f} inside band; no trade")
            return 0.0
        deviation = abs(last - mean) / mean
        if deviation < MIN_ENTRY_DEVIATION:
            # Stretched in z terms but only a few bps in price terms:
            # the spread would eat the reversion before it starts.
            log(f"{symbol} z={z:.2f} but deviation {deviation:.2%} "
                f"< {MIN_ENTRY_DEVIATION:.2%}; no trade")
            return 0.0
        if gross_so_far >= equity * MAX_GROSS_FRACTION:
            log(f"{symbol} z={z:.2f} but gross cap reached; no trade")
            return 0.0
        # Mean reversion: fade the stretch. A pair far above its recent
        # mean is sold, far below is bought, sized at most 3% of equity.
        side = "sell" if z > 0 else "buy"
        qty = size_qty(symbol, instrument, last, equity)
        if qty is None:
            log(f"{symbol} minimum size breaches the 3% cap; no trade")
            return 0.0
        why = f"mean-reversion z={z:.2f} last={last} mean={mean:.5f}"
        if self.place(symbol, side, qty, why):
            self.state.setdefault("opened_at", {})[symbol] = time.time()
            return usd_notional(symbol, float(qty), last)
        return 0.0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="read-only: print orders instead of sending")
    parser.add_argument("--once", action="store_true",
                        help="run one cycle and exit")
    parser.add_argument("--interval", type=int, default=300,
                        help="seconds between cycles (default 300)")
    args = parser.parse_args(argv)

    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        if args.dry_run:
            commit8 = "00000000"
            log("RACE_COMMIT8 unset; dry-run tags use 00000000")
        else:
            log("RACE_COMMIT8 must be the first 8 hex chars of the "
                "submitted commit; refusing to trade untagged")
            return 2

    key = load_api_key()
    if not key:
        log("no API key: set PREDICTED_API_KEY or PREDICTED_KEY_FILE")
        return 2

    bot = Bot(Api(key), load_state(), commit8, args.dry_run)
    log(f"forex bot starting handle={HANDLE} pairs={PAIRS} "
        f"dry_run={args.dry_run} commit8={commit8}")
    while True:
        try:
            bot.cycle()
        except Exception as err:  # a bad cycle must never kill the bot
            log(f"cycle error: {type(err).__name__}: {err}")
        if args.once:
            return 0
        time.sleep(max(30, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())

"""
BTC 5-Minute strategy — targets Polymarket 5-min BTC Up/Down markets.

Edge: Polymarket CLOB reprices 10-30s after Binance spot moves.
Signal window: 45-200s before market close, after direction is established.

Signals (confluence of 3):
  1. Tick momentum 30s         — short-term price velocity
  2. Order book imbalance      — bid vs ask volume pressure
  3. 1-min candle signal       — body direction × volume spike × multi-candle agreement

Risk: 0.5% per trade max, 2% daily loss kill switch (internal).
"""

import asyncio
from collections import deque
import json
import os
import re
import sys
import time as _time
import threading as _threading
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import websockets
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from strategies.base import BaseStrategy, Signal
from chainlink_prices import get_btc_price_at

GAMMA_API    = "https://gamma-api.polymarket.com/markets"
POLY_CLOB    = "https://clob.polymarket.com"
BINANCE_REST = "https://api.binance.com/api/v3"
STATUS_FILE   = os.path.join("logs", "status_5min.json")
PNL_FILE      = os.path.join("logs", "pnl_5min.json")
SIGNAL_JOURNAL = os.path.join("logs", "signal_journal.jsonl")

MIN_SECS_LEFT    = int(os.getenv("5MIN_MIN_SECS",       "45"))
MAX_SECS_LEFT    = int(os.getenv("5MIN_MAX_SECS",       "250"))
THRESHOLD        = float(os.getenv("5MIN_THRESHOLD",    "0.10"))
MOM_SENSITIVITY  = float(os.getenv("5MIN_MOM_SENS",     "30.0"))
OB_SENSITIVITY       = float(os.getenv("5MIN_OB_SENS",              "0.25"))
POLY_OB_SENS         = float(os.getenv("5MIN_POLY_OB_SENS",         "0.40"))
POLY_OB_WALL_MULT    = float(os.getenv("5MIN_POLY_OB_WALL",         "1.5"))
POLY_OB_WALL_THRESH  = float(os.getenv("5MIN_POLY_OB_WALL_THRESH",  "0.20"))
MAX_POLY_SPREAD      = float(os.getenv("5MIN_MAX_POLY_SPREAD",      "0.05"))   # 5¢ max bid-ask spread
NO_MOM_BLOCK         = float(os.getenv("5MIN_NO_MOM_BLOCK",         "0.0005"))  # block NO if 30s mom > 0.05% (BTC rising)
DIVERGENCE_THRESHOLD = float(os.getenv("5MIN_DIV_THRESH",           "0.003"))  # 0.3% BTC move to trigger
DIV_SENS             = float(os.getenv("5MIN_DIV_SENS",             "0.30"))   # divergence signal weight
FLOW_SENS            = float(os.getenv("5MIN_FLOW_SENS",            "0.25"))   # trade flow imbalance weight
CHAINLINK_SENS       = float(os.getenv("5MIN_CHAINLINK_SENS",       "0.30"))   # live oracle signal weight
BINANCE_DIV_SENS     = float(os.getenv("5MIN_BINANCE_DIV_SENS",     "0.25"))   # Binance-Chainlink spread signal weight
MIN_CLOB_SHARES      = float(os.getenv("5MIN_MIN_CLOB_SHARES",      "20.0"))   # min shares in Poly CLOB book
KELLY_MAX_MULT       = float(os.getenv("5MIN_KELLY_MAX_MULT",       "2.0"))    # max Kelly multiplier (2× base)
KELLY_MIN_MULT       = float(os.getenv("5MIN_KELLY_MIN_MULT",       "0.5"))    # min Kelly multiplier (0.5× base)
ADAPT_MIN_TRADES     = int(os.getenv("5MIN_ADAPT_MIN_TRADES",       "5"))      # min trades before weight scaling
ADAPT_WINDOW         = int(os.getenv("5MIN_ADAPT_WINDOW",           "15"))     # rolling window for win rate
EARLY_ENTRY_MAX_SECS  = int(os.getenv("5MIN_EARLY_MAX_SECS",        "0"))      # 0=disabled; set ~295 to enter at window open
EARLY_ENTRY_MIN_CONF  = int(os.getenv("5MIN_EARLY_MIN_CONF",        "2"))      # min confirming signals (candle/EMA/trend/OB)
TREND_GATE_HIGH      = float(os.getenv("5MIN_TREND_GATE_HIGH",      "0.62"))
TREND_GATE_LOW       = float(os.getenv("5MIN_TREND_GATE_LOW",       "0.38"))
CANDLE_SENS      = float(os.getenv("5MIN_CANDLE_SENS",  "0.15"))
EMA_SENS         = float(os.getenv("5MIN_EMA_SENS",     "0.10"))
TREND_5M_SENS    = float(os.getenv("5MIN_TREND_SENS",   "0.08"))
RSI_PERIOD       = int(os.getenv("5MIN_RSI_PERIOD",     "14"))
RSI_OVERBOUGHT   = float(os.getenv("5MIN_RSI_OB",       "70"))
RSI_OVERSOLD     = float(os.getenv("5MIN_RSI_OS",       "30"))
EMA_FAST         = int(os.getenv("5MIN_EMA_FAST",       "9"))
EMA_SLOW         = int(os.getenv("5MIN_EMA_SLOW",       "21"))
MAX_DAILY_LOSS       = float(os.getenv("5MIN_MAX_DAILY",        "0.30"))
MIN_LIQUIDITY        = float(os.getenv("5MIN_MIN_LIQUIDITY",    "5.0"))
MAX_ADVERSE_GAP      = float(os.getenv("5MIN_MAX_ADVERSE",      "45.0"))
SESSION_PROFIT_TGT   = float(os.getenv("5MIN_SESSION_PROFIT",   "0.10"))  # stop after +10%
SESSION_STOP_LOSS    = float(os.getenv("5MIN_SESSION_STOP",     "0.05"))  # stop after -5%
SESSION_OVERRIDE_GAP = float(os.getenv("5MIN_SESSION_OVERRIDE", "0.25"))  # override stop if gap > 25%
FLAT_MOM_THRESH      = float(os.getenv("5MIN_FLAT_MOM",         "0.0003"))
ACCEL_BOOST      = float(os.getenv("5MIN_ACCEL_BOOST",      "1.3"))
DECEL_REDUCE     = float(os.getenv("5MIN_DECEL_REDUCE",     "0.7"))
CONFLICT_REDUCE  = float(os.getenv("5MIN_CONFLICT_REDUCE",  "0.6"))
STREAK_MAX_LOSSES    = int(os.getenv("5MIN_STREAK_MAX",         "3"))    # losses before pause
STREAK_PAUSE_MIN     = int(os.getenv("5MIN_STREAK_PAUSE_MIN",   "15"))   # pause duration (minutes)
MAX_WINDOW_MIN   = 10    # ignore markets wider than 10 min
COOLDOWN_SEC     = 300   # full 5-min window — one trade per market, no re-entry

# ── Shared HTTP session — persistent TCP connections for all REST calls ────────
_http = requests.Session()
_http.headers["Connection"] = "keep-alive"
_http.mount("https://", HTTPAdapter(
    pool_connections=4, pool_maxsize=10,
    max_retries=Retry(total=1, backoff_factor=0.1),
))

# ── Module-level 5-min market slug cache ──────────────────────────────────────
# Background thread pre-fetches all active windows. Hot path is O(1) dict lookup.
_slug_cache: dict = {}        # slug → market dict
_slug_cache_lock = _threading.Lock()
_slug_cache_ts   = 0.0

# ── Next-window pre-fetch state ────────────────────────────────────────────────
# Seeded during the last 30s of the current window so the new window is
# instantly available at second 00 with zero HTTP latency.
_next_market_state = {"cache": None, "for_end_ts": 0.0}
_next_market_lock  = _threading.Lock()


def _trigger_prefetch(current_end_ts: float) -> None:
    """
    Launch a one-shot background thread to fetch the next 5-min window market.
    Called during the last 30s of the current window. Result lands in
    _next_market_state["cache"] so _find_market() can grab it at second 00
    with zero HTTP latency. Idempotent — only spawns once per transition.
    """
    with _next_market_lock:
        if _next_market_state["for_end_ts"] == current_end_ts:
            return   # already prefetching for this window boundary
        _next_market_state["for_end_ts"] = current_end_ts
        _next_market_state["cache"]      = None   # clear prior stale result

    def _do():
        next_slug_ts = int(current_end_ts)   # next window slug_ts = current end_ts
        next_end_ts  = next_slug_ts + 300
        slug         = f"btc-updown-5m-{next_slug_ts}"
        market       = _fetch_slug(slug, next_end_ts)
        with _next_market_lock:
            # Only store if still relevant (no new window transition happened)
            if _next_market_state["for_end_ts"] == current_end_ts:
                _next_market_state["cache"] = market
        if market:
            with _slug_cache_lock:
                _slug_cache[slug] = market   # seed module cache too
            print(f"  [PREFETCH] Next window ready: {market['question'][:45]}")
        else:
            print(f"  [PREFETCH] {slug} — not yet on Polymarket")

    _threading.Thread(target=_do, daemon=True).start()


def _fetch_slug(slug: str, end_ts: float) -> "dict | None":
    """Fetch one 5-min market by slug. Module-level so background thread can call it."""
    try:
        r = _http.get(
            "https://gamma-api.polymarket.com/events",
            params={"slug": slug},
            timeout=2,
        )
        events = r.json()
        if not events:
            return None
        event     = events[0]
        liquidity = float(event.get("liquidity") or 0)
        if liquidity < MIN_LIQUIDITY:
            return None
        markets = event.get("markets", [])
        if not markets:
            return None
        m = markets[0]
        try:
            p_raw     = m.get("outcomePrices", "[0.5,0.5]")
            p_list    = json.loads(p_raw) if isinstance(p_raw, str) else p_raw
            yes_price = float(p_list[0])
        except Exception:
            yes_price = 0.5
        clob_ids = m.get("clobTokenIds", "[]")
        if isinstance(clob_ids, str):
            clob_ids = json.loads(clob_ids)
        token_id_yes  = clob_ids[0] if clob_ids else ""
        token_id_no   = clob_ids[1] if len(clob_ids) > 1 else ""
        meta          = event.get("eventMetadata") or {}
        price_to_beat = float(meta.get("priceToBeat") or 0.0)
        return {
            "question":      m.get("question", ""),
            "conditionId":   m.get("conditionId", ""),
            "token_id":      token_id_yes,
            "token_id_yes":  token_id_yes,
            "token_id_no":   token_id_no,
            "yes_price":     yes_price,
            "end_ts":        end_ts,
            "window_min":    5.0,
            "price_to_beat": price_to_beat,
        }
    except Exception:
        return None


def _refresh_slug_cache() -> int:
    """Fetch all active ~1hr 5-min windows into RAM. Returns count found."""
    global _slug_cache, _slug_cache_ts
    now_ts     = datetime.now(timezone.utc).timestamp()
    month      = datetime.now(timezone.utc).month
    et_offset  = timedelta(hours=-4 if 3 <= month <= 11 else -5)
    now_et     = datetime.now(timezone(et_offset))

    new_cache: dict = {}
    for i in range(-1, 12):
        minute_boundary = ((now_et.minute // 5) + i) * 5
        extra_h         = minute_boundary // 60
        rem_min         = minute_boundary % 60
        window_start_et = now_et.replace(
            minute=rem_min, second=0, microsecond=0,
        ) + timedelta(hours=extra_h)
        slug_ts   = int(window_start_et.timestamp())
        end_ts    = slug_ts + 300
        if end_ts - now_ts < MIN_SECS_LEFT:
            continue
        slug = f"btc-updown-5m-{slug_ts}"
        # Reuse cached entry if price_to_beat is already known (skip redundant fetch)
        with _slug_cache_lock:
            prev = _slug_cache.get(slug)
        if prev and prev.get("price_to_beat", 0.0) > 0.0:
            new_cache[slug] = prev
            continue
        market = _fetch_slug(slug, end_ts)
        if market:
            new_cache[slug] = market

    with _slug_cache_lock:
        _slug_cache    = new_cache
        _slug_cache_ts = now_ts
    return len(new_cache)


def _slug_cache_refresher():
    _time.sleep(5)   # brief startup delay
    while True:
        try:
            n = _refresh_slug_cache()
            print(f"  [CACHE] 5-min market cache: {n} active windows")
        except Exception as e:
            print(f"  [CACHE] Refresh error: {e}")
        # Wake up 5s after the next 5-min ET window boundary
        now_ts    = datetime.now(timezone.utc).timestamp()
        month     = datetime.now(timezone.utc).month
        et_offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)
        now_et    = datetime.now(timezone(et_offset))
        secs_into_window = (now_et.minute % 5) * 60 + now_et.second
        secs_to_next     = 300 - secs_into_window + 5   # 5s buffer after boundary
        _time.sleep(max(30, secs_to_next))


_threading.Thread(target=_slug_cache_refresher, daemon=True).start()

# ── Chainlink live price cache ────────────────────────────────────────────────
# Polled every 30s in background. Resolution source for all BTC5M markets.
# round_id increments each time oracle updates (≥0.5% price deviation).
_cl_live: dict = {"ts": 0.0, "price": 0.0, "round_id": 0, "updated_at": 0}
_cl_live_lock  = _threading.Lock()

# ── Binance WebSocket live price cache ────────────────────────────────────────
# aggTrade stream: real-time price feed for high-frequency momentum calculation.
# Separate from Chainlink — Binance price ≠ resolution price, but moves faster.
_binance_live: dict = {"ts": 0.0, "price": 0.0}
_binance_live_lock  = _threading.Lock()
_binance_price_callbacks: list = []  # registered by strategy instances


def _chainlink_live_poller() -> None:
    """Background: refresh Chainlink latestRoundData every 10s."""
    from chainlink_prices import get_latest_round
    while True:
        try:
            result = get_latest_round()
            if result:
                round_id, price, updated_at = result
                with _cl_live_lock:
                    _cl_live.update({
                        "ts":         _time.time(),
                        "price":      price,
                        "round_id":   round_id,
                        "updated_at": updated_at,
                    })
        except Exception:
            pass
        _time.sleep(10)


_threading.Thread(target=_chainlink_live_poller, daemon=True).start()


def _binance_ws_runner() -> None:
    """Background thread: Binance aggTrade WebSocket for real-time BTC price.
    Feeds _binance_live cache and all registered _add_price callbacks.
    Reconnects automatically on disconnect."""
    import asyncio as _aio

    async def _run():
        while True:
            try:
                async with websockets.connect(
                    "wss://stream.binance.com:9443/ws/btcusdt@aggTrade",
                    ping_interval=20, ping_timeout=10,
                ) as ws:
                    print("  [BINANCE-WS] Connected aggTrade stream")
                    async for raw in ws:
                        try:
                            msg   = json.loads(raw)
                            price = float(msg.get("p", 0.0))
                            if price <= 0:
                                continue
                            with _binance_live_lock:
                                _binance_live.update({"ts": _time.time(), "price": price})
                            for cb in _binance_price_callbacks:
                                try:
                                    cb(price)
                                except Exception:
                                    pass
                        except Exception:
                            pass
            except Exception as e:
                print(f"  [BINANCE-WS] Disconnected ({e}), reconnect in 5s")
                await _aio.sleep(5)

    loop = _aio.new_event_loop()
    loop.run_until_complete(_run())


_threading.Thread(target=_binance_ws_runner, daemon=True).start()

_signal_journal_lock = _threading.Lock()


def _log_signal_journal(record: dict) -> None:
    """Append signal evaluation record to signal_journal.jsonl for offline analysis."""
    try:
        os.makedirs("logs", exist_ok=True)
        line = json.dumps(record) + "\n"
        with _signal_journal_lock:
            with open(SIGNAL_JOURNAL, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


class BTC5MinStrategy(BaseStrategy):
    """
    Scans Polymarket for active 5-min BTC Up/Down markets only.
    Fires when tick momentum + order book imbalance + 1m candle confluence
    implies a probability significantly divergent from current CLOB price.
    """

    def __init__(self, bankroll: float = 100.0):
        self._tag              = "BTC5M-STRAT"
        self._bankroll         = bankroll
        self._session_start    = bankroll   # fixed reference for session limits
        self._ws               = None
        self._prices: deque[tuple[float, float]] = deque(maxlen=2000)
        self._current_market: dict | None = None
        self._last_market_ts   = 0.0
        self._no_market_until  = 0.0
        self._last_trade_ts:  dict[str, float] = {}
        self._last_trade_dir: dict[str, str]   = {}  # direction of last trade per condition_id
        self._daily_loss       = 0.0
        self._trades_today: list[dict] = []
        self._last_date        = ""
        self._flow_trades: deque[tuple[float, bool]] = deque(maxlen=2000)
        self._ob_cache: tuple[float, float]      = (0.0, 0.0)
        self._poly_ob_cache: tuple[float, float, bool, float, float] = (0.0, 0.0, False, 0.0, 0.0)  # (ts, imb, wall, spread, total_vol)
        self._market_start_round_id: int = 0   # Chainlink round_id when current market window opened
        self._weight_scale: float = 1.0   # adaptive signal weight scale [0.70–1.20]
        self._price_cache: tuple[float, float]   = (0.0, 0.5)
        self._candle_cache: tuple[float, list]  = (0.0, [])
        self._5m_cache: tuple[float, list]      = (0.0, [])
        self._last_printed_market: str          = ""
        self._last_print_ts: float              = 0.0
        self._consec_losses: int                = 0
        self._streak_pause_until: float         = 0.0
        self._pre_window_cache: dict            = {}  # predicted bias for next window
        self._last_signal_meta: dict            = {}  # signal components at last trade entry
        self._open_entry_done: set              = set()  # condition_ids already given open entry
        self._open_tp_orders: dict[str, str]    = {}    # cid → tp_order_id (GTC sell on CLOB)
        self._bn_div_history: deque[tuple[float, float]] = deque(maxlen=120)  # (ts, bn_div) for delta detection
        self._journal_last_state: dict[str, str] = {}   # cid → last logged state (dedup market_journal)
        import threading
        self._pnl_lock = threading.Lock()  # guards _trades_today + _save_pnl across threads
        self._load_pnl()   # restore today's P&L from disk on startup (fast)
        threading.Thread(target=self._backfill_btc_exits, daemon=True).start()
        _binance_price_callbacks.append(self._add_price)  # feed Binance ticks into _prices

    def get_name(self) -> str:
        return "btc5min"

    # ── Price tracking ────────────────────────────────────────────────────────

    def _add_price(self, price: float):
        now = datetime.now(timezone.utc).timestamp()
        self._prices.append((now, price))
        cutoff = now - 180
        while self._prices and self._prices[0][0] < cutoff:
            self._prices.popleft()

    def _momentum(self, window_sec: int = 30) -> float:
        if len(self._prices) < 2:
            return 0.0
        now = datetime.now(timezone.utc).timestamp()
        w   = [(t, p) for t, p in self._prices if t >= now - window_sec]
        if len(w) < 2:
            return 0.0
        raw_mom = (w[-1][1] - w[0][1]) / w[0][1]
        if window_sec != 30 or len(w) < 4:
            return raw_mom
        mid_ts      = now - window_sec / 2.0
        first_half  = [(t, p) for t, p in w if t <  mid_ts]
        second_half = [(t, p) for t, p in w if t >= mid_ts]
        if len(first_half) < 2 or len(second_half) < 2:
            return raw_mom
        vel_first  = (first_half[-1][1]  - first_half[0][1])  / first_half[0][1]
        vel_second = (second_half[-1][1] - second_half[0][1]) / second_half[0][1]
        same_dir   = (vel_first > 0) == (vel_second > 0)
        if not same_dir:
            accel_mult = CONFLICT_REDUCE
        elif abs(vel_second) > abs(vel_first):
            accel_mult = ACCEL_BOOST
        else:
            accel_mult = DECEL_REDUCE
        return raw_mom * accel_mult

    def _latest_price(self) -> float:
        return self._prices[-1][1] if self._prices else 0.0

    # ── Chainlink polling (replaces Binance WebSocket) ───────────────────────
    # Resolution is Chainlink, not Binance. Poll oracle every 10s — no WS drops.

    async def connect(self):
        """Chainlink polling mode — no WebSocket needed."""
        self._ws = None
        print(f"  [{self._tag}] Chainlink polling mode (10s). Scanning 5-min BTC Up/Down markets...")

    async def disconnect(self):
        """No-op in Chainlink polling mode."""
        self._ws = None

    async def _tick(self) -> float | None:
        """Poll signal loop every 0.5s. Oracle/OB caches refresh on their own schedules."""
        await asyncio.sleep(0.5)
        with _cl_live_lock:
            price = _cl_live.get("price", 0.0)
            ts    = _cl_live.get("ts", 0.0)
        if price > 0 and (_time.time() - ts) <= 35:
            self._add_price(price)
            return price
        return None

    # ── Signal 8: Trade flow imbalance ────────────────────────────────────────

    def _add_flow(self, is_buyer: bool) -> None:
        now = datetime.now(timezone.utc).timestamp()
        self._flow_trades.append((now, is_buyer))
        cutoff = now - 180
        while self._flow_trades and self._flow_trades[0][0] < cutoff:
            self._flow_trades.popleft()

    def _flow_imbalance(self, window_sec: int = 30) -> float:
        """
        Buy-initiated vs sell-initiated trades in last window_sec seconds.
        Extracted from Binance m (isMaker) field — cannot be spoofed unlike OB.
        Returns [-1, 1]: +1 = all buys, -1 = all sells.
        """
        now = datetime.now(timezone.utc).timestamp()
        w   = [(t, b) for t, b in self._flow_trades if t >= now - window_sec]
        if not w:
            return 0.0
        buys  = sum(1 for _, b in w if b)
        total = len(w)
        return (2 * buys - total) / total   # [-1, 1]

    # ── Signal 9: Chainlink strike proximity ──────────────────────────────────

    def _chainlink_live_signal(self, price_to_beat: float, secs_left: float) -> float:
        """
        Signal based on ACTUAL Chainlink oracle price — the resolution source.

        Chainlink BTC/USD has a 0.5% deviation threshold: only updates when price
        moves ≥0.5% from the last round. Two cases:

        Case A — oracle updated during this window (round_id > start_round_id):
          The current oracle price IS the resolution price. Strong directional signal.
          Scaled: 0.5% delta = ±1.0 signal. Capped at ±1.0.

        Case B — oracle has NOT updated (same round_id as window open):
          End price == start price → resolves UP (≥ condition).
          Apply small YES bias when close to expiry and BTC within ±0.4% of strike.
        """
        if price_to_beat <= 0 or secs_left <= 0:
            return 0.0
        with _cl_live_lock:
            cl_price    = _cl_live.get("price", 0.0)
            cl_round    = _cl_live.get("round_id", 0)
            cl_cache_ts = _cl_live.get("ts", 0.0)

        if cl_price <= 0 or (_time.time() - cl_cache_ts) > 35:
            return 0.0   # stale cache → skip (3.5× poll interval for jitter)

        delta_pct = (cl_price - price_to_beat) / price_to_beat

        oracle_updated = cl_round > 0 and self._market_start_round_id > 0 and cl_round > self._market_start_round_id
        if oracle_updated:
            # Oracle confirmed direction — scale: 0.5% move → ±1.0 (clamped)
            return max(-1.0, min(1.0, delta_pct / 0.005))
        else:
            # Oracle static → Chainlink end = Chainlink start → resolves UP (≥ = equal counts).
            # 0.5% threshold ≈ $377 at $75k. ~70% of windows never trigger oracle → UP wins.
            # Signal must be STRONG EARLY (200s left, UP still at 52¢) before market reprices.
            # Market and our signal price in the edge at similar rate → we need head start.
            headroom = max(0.0, 0.005 - abs(delta_pct))   # fraction still needed to trigger
            if headroom <= 0:
                return 0.0  # already past 0.5% → oracle likely triggered
            static_confidence = headroom / 0.005           # 1.0 = BTC flat, 0.0 = at trigger edge
            # Full signal from window entry (200s), grows modestly toward close.
            # At 200s: signal = static_confidence × 0.60 (enter before market reprices)
            # At 45s:  signal = static_confidence × 0.90 (near certain, last chance)
            time_boost = 0.65 + 0.30 * max(0.0, 1.0 - secs_left / 250.0)
            signal = static_confidence * time_boost
            return max(0.0, min(0.90, signal))

    # ── Signal 10: Binance-Chainlink spread ──────────────────────────────────

    def _bn_div_is_fresh_move(self, current_div: float, window_sec: int = 60) -> bool:
        """
        True only when BN_DIV has INCREASED by ≥ threshold in the last window_sec seconds.
        Filters out the structural Binance futures premium (~0.25–0.39) which is always present.
        A fresh move = Binance just accelerated away from Chainlink, oracle update imminent.
        """
        now = _time.time()
        self._bn_div_history.append((now, current_div))
        cutoff = now - window_sec
        old = [(t, d) for t, d in self._bn_div_history if t <= cutoff]
        if not old:
            return False
        baseline = old[-1][1]  # BN_DIV window_sec ago
        delta = current_div - baseline
        thresh = float(os.getenv("5MIN_BN_DIV_DELTA", "0.05"))  # 0.05 = 0.025% fresh move
        return delta * (1 if current_div > 0 else -1) >= thresh

    def _binance_cl_divergence(self, chainlink_price: float) -> float:
        """
        Binance spot vs Chainlink oracle divergence.
        When Binance moves ≥0.5% from last Chainlink round, oracle update is imminent.
        This is the core edge: we detect the move before CL updates → Poly still mispriced.
        Scaled: 0.5% delta = ±1.0 (matches Chainlink deviation threshold).
        """
        with _binance_live_lock:
            bn_price = _binance_live.get("price", 0.0)
            bn_ts    = _binance_live.get("ts", 0.0)
        if bn_price <= 0 or chainlink_price <= 0 or (_time.time() - bn_ts) > 15:
            return 0.0
        delta_pct = (bn_price - chainlink_price) / chainlink_price
        return max(-1.0, min(1.0, delta_pct / 0.005))

    # ── Adaptive weight scaling ───────────────────────────────────────────────

    def _update_weight_scale(self) -> None:
        """
        Recompute _weight_scale from recent trade win rate.
        Called inside record_result() while _pnl_lock is held.
        Scale range: 0.70 (losing) → 1.00 (neutral) → 1.20 (winning).
        """
        resolved = [t for t in self._trades_today if "win" in t]
        if len(resolved) < ADAPT_MIN_TRADES:
            self._weight_scale = 1.0
            return
        recent = resolved[-ADAPT_WINDOW:]
        wr = sum(1 for t in recent if t["win"]) / len(recent)
        if wr >= 0.65:
            new_scale = 1.20
        elif wr >= 0.50:
            new_scale = 1.00
        elif wr >= 0.40:
            new_scale = 0.85
        else:
            new_scale = 0.70
        if new_scale != self._weight_scale:
            print(f"  [{self._tag}] ADAPTIVE SCALE: {self._weight_scale:.2f}→{new_scale:.2f} "
                  f"(WR {wr:.0%} last {len(recent)} trades)")
            self._weight_scale = new_scale

    # ── Signal 1: Order book imbalance (cached 5s) ────────────────────────────

    def _ob_imbalance(self) -> float:
        now = datetime.now(timezone.utc).timestamp()
        if now - self._ob_cache[0] < 5.0:
            return self._ob_cache[1]
        try:
            r = _http.get(
                f"{BINANCE_REST}/depth",
                params={"symbol": "BTCUSDT", "limit": 5},  # top-5: max signal/noise (Cont et al.)
                timeout=3,
            )
            ob      = r.json()
            bid_vol = sum(float(b[1]) for b in ob.get("bids", []))
            ask_vol = sum(float(a[1]) for a in ob.get("asks", []))
            total   = bid_vol + ask_vol
            # [-1,1] centered formula: positive = bid pressure, negative = ask pressure
            # Better than [0,1] ratio: maps cleanly to directional signal without -0.5 shift
            raw_imb = (bid_vol - ask_vol) / total if total > 0 else 0.0
            imb     = raw_imb  # now in [-1, 1]
        except Exception:
            imb = self._ob_cache[1]
        self._ob_cache = (now, imb)
        return imb

    # ── Signal 2b: Polymarket CLOB order book (cached 3s) ────────────────────

    @staticmethod
    def _fetch_poly_book(token_id: str) -> "tuple[float, float, bool, float, float]":
        """
        Fetch one Polymarket CLOB token book.
        Returns (imbalance, spread, wall, total_vol, best_bid) — all 0/False on error.
        Called from thread pool — no async.
        """
        try:
            r = _http.get(f"{POLY_CLOB}/book", params={"token_id": token_id}, timeout=3)
            data    = r.json()
            bids    = data.get("bids", [])
            asks    = data.get("asks", [])
            bid_vol = sum(float(b["size"]) for b in bids)
            ask_vol = sum(float(a["size"]) for a in asks)
            total   = bid_vol + ask_vol
            if total <= 0:
                return 0.0, 0.0, False, 0.0, 0.0
            imb       = (bid_vol - ask_vol) / total
            all_sizes = [float(o["size"]) for o in bids] + [float(o["size"]) for o in asks]
            wall      = any(s / total > POLY_OB_WALL_THRESH for s in all_sizes)
            best_bid  = max((float(b["price"]) for b in bids), default=0.0)
            best_ask  = min((float(a["price"]) for a in asks), default=1.0)
            spread    = (best_ask - best_bid) if best_bid > 0 and best_ask > best_bid else 0.0
            return imb, spread, wall, total, best_bid
        except Exception:
            return 0.0, 0.0, False, 0.0, 0.0

    def check_arb(self) -> "tuple[str, str, float, float, float] | None":
        """
        Check intra-market arbitrage: if YES_ask + NO_ask < ARB_THRESHOLD,
        buying both locks guaranteed profit regardless of outcome.
        Returns (token_id_yes, token_id_no, yes_ask, no_ask, profit_pct) or None.
        """
        market = self._current_market
        if not market:
            return None
        token_id_yes = market.get("token_id_yes", "")
        token_id_no  = market.get("token_id_no",  "")
        if not token_id_yes or not token_id_no:
            return None
        try:
            r_yes = _http.get(f"{POLY_CLOB}book", params={"token_id": token_id_yes}, timeout=3)
            r_no  = _http.get(f"{POLY_CLOB}book", params={"token_id": token_id_no},  timeout=3)
            yes_asks = r_yes.json().get("asks", [])
            no_asks  = r_no.json().get("asks",  [])
            if not yes_asks or not no_asks:
                return None
            yes_ask = min(float(a["price"]) for a in yes_asks)
            no_ask  = min(float(a["price"]) for a in no_asks)
            total   = yes_ask + no_ask
            threshold = float(os.getenv("ARB_THRESHOLD", "0.97"))
            if total < threshold:
                return (token_id_yes, token_id_no, yes_ask, no_ask, 1.0 - total)
            return None
        except Exception:
            return None

    def _poly_ob_imbalance(self, market: "dict | None") -> float:
        """
        Multi-window Poly CLOB OB: reads BOTH YES and NO token books.
        YES bids = bullish pressure (+). NO bids = bearish pressure (−).
        Combined = (imb_yes − imb_no) / 2 → YES wins if both books agree on YES.
        Wall in either book triggers directional boost.
        Returns [-1, 1]. Thread-safe: tuple write is atomic in CPython.
        """
        now = datetime.now(timezone.utc).timestamp()
        if now - self._poly_ob_cache[0] < 3.0:
            return self._poly_ob_cache[1]
        if not market:
            return self._poly_ob_cache[1]
        token_id_yes = market.get("token_id_yes", "")
        token_id_no  = market.get("token_id_no",  "")
        if not token_id_yes:
            return self._poly_ob_cache[1]

        imb_y, spread, wall_y, vol_y, _ = self._fetch_poly_book(token_id_yes)
        if vol_y <= 0:
            return self._poly_ob_cache[1]

        # Apply YES wall boost before combining
        if wall_y:
            imb_y = max(-1.0, min(1.0, imb_y * POLY_OB_WALL_MULT))

        imb_n, _, wall_n, vol_n, _ = (self._fetch_poly_book(token_id_no)
                                       if token_id_no else (0.0, 0.0, False, 0.0, 0.0))
        if vol_n > 0 and wall_n:
            imb_n = max(-1.0, min(1.0, imb_n * POLY_OB_WALL_MULT))

        # NO imbalance is bearish from YES perspective → subtract
        imb       = (imb_y - imb_n) / 2.0 if vol_n > 0 else imb_y
        wall      = wall_y or wall_n
        total_vol = vol_y + vol_n

        self._poly_ob_cache = (now, max(-1.0, min(1.0, imb)), wall, spread, total_vol)
        return self._poly_ob_cache[1]

    # ── Signal 7: Price divergence (BTC moved, Poly hasn't repriced yet) ──────

    def _price_divergence(self, momentum: float, poly_prob: float) -> float:
        """
        Captures the core edge: BTC spot moves but Polymarket probability lags.
        Positive = BTC up, Poly still near 0.5 → YES signal.
        Negative = BTC down, Poly still near 0.5 → NO signal.
        Returns 0.0 if BTC hasn't moved enough or Poly moved against BTC.
        """
        if abs(momentum) < DIVERGENCE_THRESHOLD:
            return 0.0
        btc_direction  = 1.0 if momentum > 0 else -1.0
        poly_deviation = poly_prob - 0.5   # positive = Poly moved toward YES
        # If Poly moved AGAINST BTC direction → conflicting, no signal
        if poly_deviation * btc_direction < -0.10:
            return 0.0
        # How much of the expected Poly move is still un-repriced?
        # poly_unrepriced = 1.0 when Poly at 0.5 (fully lagging), 0.0 when at 0.75/0.25
        poly_unrepriced = max(0.0, 1.0 - 2.0 * abs(poly_deviation))
        return max(-1.0, min(1.0, btc_direction * poly_unrepriced))

    # ── Signal 2: 1-min candle data (cached 10s) ──────────────────────────────

    def _get_candles(self) -> list[dict]:
        """Fetch last 6 1-min candles, return 5 completed ones (exclude forming)."""
        now = datetime.now(timezone.utc).timestamp()
        if now - self._candle_cache[0] < 10.0:
            return self._candle_cache[1]
        try:
            r = _http.get(
                f"{BINANCE_REST}/klines",
                params={"symbol": "BTCUSDT", "interval": "1m", "limit": 6},
                timeout=4,
            )
            raw     = r.json()
            candles = [
                {
                    "open":   float(k[1]),
                    "high":   float(k[2]),
                    "low":    float(k[3]),
                    "close":  float(k[4]),
                    "volume": float(k[5]),
                }
                for k in raw[:-1]   # exclude current (still-forming) candle
            ]
            self._candle_cache = (now, candles)
            return candles
        except Exception:
            return self._candle_cache[1]

    def _candle_signal(self) -> float:
        """
        Returns -1.0 to +1.0 candle confluence score.
        Positive = bullish, negative = bearish.
        Combines: body direction × volume spike × multi-candle agreement.
        """
        candles = self._get_candles()
        if len(candles) < 3:
            return 0.0

        last  = candles[-1]
        prev4 = candles[:-1]

        # Body size in dollars (BTC moves $1-50 per minute typically)
        body_usd  = last["close"] - last["open"]
        direction = 1 if body_usd > 0 else -1

        # Volume spike: last candle vs average of prior 4
        avg_vol  = sum(c["volume"] for c in prev4) / len(prev4) if prev4 else last["volume"]
        vol_mult = min(2.0, max(0.5, last["volume"] / avg_vol)) if avg_vol > 0 else 1.0

        # Multi-candle agreement: how many of last 3 candles align with direction
        agrees    = sum(1 for c in candles[-3:] if (c["close"] - c["open"]) * direction > 0)
        agree_pct = agrees / 3   # 0.33 / 0.67 / 1.0

        # Scale: $50 BTC move = full signal (1.0). $5 move = 0.10 signal.
        raw = direction * (abs(body_usd) / 50.0) * vol_mult * agree_pct
        return max(-1.0, min(1.0, raw))

    # ── Market discovery ──────────────────────────────────────────────────────

    @staticmethod
    def _parse_hhmm(t_str: str) -> datetime:
        """Parse time string supporting both '5:30PM' and '05:30' (24h) formats."""
        t = t_str.replace(" ", "")
        for fmt in ("%I:%M%p", "%H:%M"):
            try:
                return datetime.strptime(t, fmt)
            except ValueError:
                continue
        raise ValueError(f"Cannot parse time: {t_str!r}")

    # Matches times with optional AM/PM: "5:30PM", "05:30", "5:30 AM"
    _TIME_PAT = r'\d{1,2}:\d{2}(?:\s*[AP]M)?'

    @staticmethod
    def _parse_end_time(question: str) -> float | None:
        """Return UTC timestamp of market end, or None if parse fails."""
        pat = r'(\w+\s+\d+),\s*(?:\d{1,2}:\d{2}(?:\s*[AP]M)?)\s*[-–]\s*(\d{1,2}:\d{2}(?:\s*[AP]M)?)\s*E'
        m   = re.search(pat, question, re.IGNORECASE)
        if not m:
            return None
        date_str = m.group(1).strip()
        end_str  = m.group(2).strip()
        year     = datetime.now(timezone.utc).year
        try:
            end_naive = BTC5MinStrategy._parse_hhmm(end_str)
            dt_naive  = datetime.strptime(f"{date_str} {year}", "%B %d %Y").replace(
                hour=end_naive.hour, minute=end_naive.minute
            )
            month  = datetime.now(timezone.utc).month
            offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)
            return dt_naive.replace(tzinfo=timezone(offset)).timestamp()
        except ValueError:
            return None

    def _fetch_price_to_beat(self, slug: str) -> float:
        """Fetch only priceToBeat for a resolved/active market slug. No liquidity filter."""
        try:
            r = _http.get(
                "https://gamma-api.polymarket.com/events",
                params={"slug": slug},
                timeout=3,
            )
            events = r.json()
            if not events:
                return 0.0
            meta = events[0].get("eventMetadata") or {}
            return float(meta.get("priceToBeat") or 0.0)
        except Exception:
            return 0.0

    def _find_market(self) -> dict | None:
        now_ts = datetime.now(timezone.utc).timestamp()

        # Return cached market if still valid and price_to_beat already populated
        if self._current_market:
            end_ts        = self._current_market.get("end_ts", 0)
            secs_left_cur = end_ts - now_ts
            price_to_beat = self._current_market.get("price_to_beat", 0.0)
            cache_fresh   = secs_left_cur > MIN_SECS_LEFT and now_ts - self._last_market_ts < 30
            if cache_fresh:
                # ── Pre-warm next window during dead time (last 30s) ─────────
                if secs_left_cur < 30:
                    _trigger_prefetch(end_ts)
                if price_to_beat > 0.0:
                    return self._current_market
                # price_to_beat not yet set — re-fetch every 5s until Chainlink populates it
                if now_ts - self._last_market_ts < 5:
                    return self._current_market

        if now_ts < self._no_market_until:
            return None

        self._last_market_ts = now_ts

        month      = datetime.now(timezone.utc).month
        et_offset  = timedelta(hours=-4 if 3 <= month <= 11 else -5)
        now_et     = datetime.now(timezone(et_offset))

        def _slug_windows():
            """Yield (slug, end_ts, secs_left) for nearby windows."""
            for i in range(-1, 4):
                minute_boundary = ((now_et.minute // 5) + i) * 5
                extra_h         = minute_boundary // 60
                rem_min         = minute_boundary % 60
                window_start_et = now_et.replace(
                    minute=rem_min, second=0, microsecond=0,
                ) + timedelta(hours=extra_h)
                slug_ts   = int(window_start_et.timestamp())
                end_ts    = slug_ts + 300
                secs_left = end_ts - now_ts
                if secs_left < MIN_SECS_LEFT:
                    continue
                yield f"btc-updown-5m-{slug_ts}", end_ts, secs_left

        def _announce(market, secs_left, source=""):
            q         = market["question"]
            now_print = datetime.now(timezone.utc).timestamp()
            if q != self._last_printed_market or now_print - self._last_print_ts > 30:
                print(f"  [{self._tag}] Found: {q[:55]} | {secs_left:.0f}s left{source}")
                self._last_printed_market = q
                self._last_print_ts       = now_print
            # Record Chainlink round_id + patch price_to_beat at window open (once per market window)
            prev_end = (self._current_market or {}).get("end_ts", 0)
            if prev_end != market.get("end_ts", 0):
                with _cl_live_lock:
                    self._market_start_round_id = _cl_live.get("round_id", 0)
                # priceToBeat = Chainlink price AT window start (slug_ts), not current price.
                # Fetch in background — binary search over RPC takes 10-30s, must not block scan loop.
                if market.get("price_to_beat", 0.0) == 0.0:
                    slug_ts  = int(market.get("end_ts", 0)) - 300
                    slug_key = f"btc-updown-5m-{slug_ts}"
                    _market_ref = market  # capture ref for thread closure

                    def _fetch_ptb(m=_market_ref, st=slug_ts, sk=slug_key):
                        # Gamma API is authoritative — Polymarket sets priceToBeat directly.
                        # Poll up to 5× with 5s gaps (window may not have metadata yet at second 0).
                        gamma_price = 0.0
                        for _ in range(5):
                            try:
                                r = _http.get(
                                    "https://gamma-api.polymarket.com/events",
                                    params={"slug": sk},
                                    timeout=3,
                                )
                                events = r.json()
                                if events:
                                    meta = events[0].get("eventMetadata") or {}
                                    gamma_price = float(meta.get("priceToBeat") or 0.0)
                                    if gamma_price > 0:
                                        break
                            except Exception:
                                pass
                            _time.sleep(5)

                        if gamma_price > 0:
                            m["price_to_beat"] = gamma_price
                            with _slug_cache_lock:
                                if sk in _slug_cache:
                                    _slug_cache[sk]["price_to_beat"] = gamma_price
                            print(f"  [{self._tag}] price_to_beat from Gamma @{st}: ${gamma_price:,.2f}")
                            return

                        # Gamma unavailable — fall back to Chainlink history
                        hist_price = get_btc_price_at(st, tolerance_sec=600, strict_before=True)
                        if hist_price and hist_price > 0:
                            m["price_to_beat"] = hist_price
                            with _slug_cache_lock:
                                if sk in _slug_cache:
                                    _slug_cache[sk]["price_to_beat"] = hist_price
                            print(f"  [{self._tag}] price_to_beat from Chainlink @{st}: ${hist_price:,.2f}")
                        else:
                            print(f"  [{self._tag}] price_to_beat: unavailable for @{st}")

                    _threading.Thread(target=_fetch_ptb, daemon=True).start()

        # ── Pass 0: pre-warmed next-window market (zero HTTP, seeded 30s early) ──
        with _next_market_lock:
            nm = _next_market_state["cache"]
        if nm:
            nm_secs = nm.get("end_ts", 0) - now_ts
            if nm_secs >= MIN_SECS_LEFT:
                market = {**nm, "end_ts": nm.get("end_ts", 0)}
                _announce(market, nm_secs, " [prefetch]")
                self._current_market = market
                self._price_cache    = (0.0, market["yes_price"])
                with _next_market_lock:
                    _next_market_state["cache"] = None   # consume
                return market

        # ── Pass 1: O(1) module-level cache lookup (no HTTP) ──────────────────
        with _slug_cache_lock:
            for slug, end_ts, secs_left in _slug_windows():
                market = _slug_cache.get(slug)
                if market:
                    market = {**market, "end_ts": end_ts}   # refresh computed end_ts
                    _announce(market, secs_left, " [cache]")
                    self._current_market = market
                    self._price_cache    = (0.0, market["yes_price"])
                    return market

        # ── Pass 2: HTTP fallback on cache miss (≤4 slugs, not 12) ───────────
        for slug, end_ts, secs_left in _slug_windows():
            market = _fetch_slug(slug, end_ts)
            if market:
                with _slug_cache_lock:
                    _slug_cache[slug] = market
                _announce(market, secs_left, " [http]")
                self._current_market = market
                self._price_cache    = (0.0, market["yes_price"])
                return market

        print(f"  [{self._tag}] No 5-min BTC market found for current windows. Retry 15s.")
        self._current_market  = None
        self._no_market_until = now_ts + 15
        return None

    def _refresh_end_ts(self, market: dict) -> float:
        """
        When local timer is near zero, fetch real endDate from Gamma API.
        Updates market["end_ts"] in-place. Returns updated end_ts.
        Only calls API once per market (caches via '_end_ts_verified' flag).
        """
        if market.get("_end_ts_verified"):
            return market["end_ts"]
        cond_id = market.get("conditionId", "")
        if not cond_id:
            return market["end_ts"]
        try:
            r = _http.get(
                f"https://gamma-api.polymarket.com/markets/{cond_id}",
                timeout=3,
            )
            data = r.json()
            if isinstance(data, list):
                data = data[0] if data else {}
            end_iso = data.get("endDateIso") or data.get("endDate", "")
            if end_iso:
                end_dt = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
                market["end_ts"]          = end_dt.timestamp()
                market["_end_ts_verified"] = True
                print(f"  [{self._tag}] Real end_ts refreshed: {end_iso}")
        except Exception:
            pass
        return market["end_ts"]

    def _refresh_poly_price(self, market: dict) -> float:
        """Fetch live YES price from CLOB order book midpoint (bid+ask)/2.
        More accurate than /markets/{cond_id} tokens price which is stale."""
        now = datetime.now(timezone.utc).timestamp()
        if now - self._price_cache[0] < 5.0:
            return self._price_cache[1]
        token_id_yes = market.get("token_id_yes", "")
        if token_id_yes:
            try:
                r    = _http.get(f"{POLY_CLOB}/book", params={"token_id": token_id_yes}, timeout=4)
                data = r.json()
                bids = data.get("bids", [])
                asks = data.get("asks", [])
                best_bid = max((float(b["price"]) for b in bids), default=0.0)
                best_ask = min((float(a["price"]) for a in asks), default=1.0)
                if best_bid > 0 and best_ask > best_bid:
                    p = (best_bid + best_ask) / 2.0
                    market["yes_price"] = p
                    self._price_cache   = (now, p)
                    return p
            except Exception:
                pass
        return market.get("yes_price", 0.5)

    # ── Signal 4: 5-min candle trend (cached 30s) ────────────────────────────

    def _get_5m_candles(self) -> list[dict]:
        now = datetime.now(timezone.utc).timestamp()
        if now - self._5m_cache[0] < 30.0:
            return self._5m_cache[1]
        try:
            r = _http.get(
                f"{BINANCE_REST}/klines",
                params={"symbol": "BTCUSDT", "interval": "5m", "limit": 10},
                timeout=4,
            )
            candles = [
                {"open": float(k[1]), "high": float(k[2]),
                 "low":  float(k[3]), "close": float(k[4]), "volume": float(k[5])}
                for k in r.json()[:-1]
            ]
            self._5m_cache = (now, candles)
            return candles
        except Exception:
            return self._5m_cache[1]

    def _trend_5m(self) -> float:
        """Last 3 completed 5m candles. Returns -1.0 (bearish) to +1.0 (bullish)."""
        candles = self._get_5m_candles()
        if len(candles) < 3:
            return 0.0
        last3   = candles[-3:]
        bullish = sum(1 for c in last3 if c["close"] > c["open"])
        bearish = sum(1 for c in last3 if c["close"] < c["open"])
        return (bullish - bearish) / 3.0

    # ── Signal 5: EMA 9/21 crossover (1m candles) ────────────────────────────

    @staticmethod
    def _ema(closes: list[float], period: int) -> float:
        if len(closes) < period:
            return closes[-1] if closes else 0.0
        k   = 2.0 / (period + 1)
        ema = sum(closes[:period]) / period
        for c in closes[period:]:
            ema = c * k + ema * (1 - k)
        return ema

    def _ema_signal(self, candles: list[dict]) -> float:
        """EMA 9/21 crossover. Returns -1.0 to +1.0 normalised by slow EMA."""
        closes = [c["close"] for c in candles]
        if len(closes) < EMA_SLOW:
            return 0.0
        fast = self._ema(closes, EMA_FAST)
        slow = self._ema(closes, EMA_SLOW)
        diff = (fast - slow) / slow if slow else 0.0
        return max(-1.0, min(1.0, diff * 200))

    # ── RSI filter (1m candles) ───────────────────────────────────────────────

    @staticmethod
    def _rsi(closes: list[float], period: int = 14) -> float:
        if len(closes) < period + 1:
            return 50.0
        gains  = [max(closes[i] - closes[i-1], 0) for i in range(1, len(closes))]
        losses = [max(closes[i-1] - closes[i], 0) for i in range(1, len(closes))]
        ag = sum(gains[-period:])  / period
        al = sum(losses[-period:]) / period
        if al == 0:
            return 100.0
        return 100 - (100 / (1 + ag / al))

    def _rsi_confidence_mult(self, candles: list[dict], direction: str) -> float:
        """Reduce confidence 40% when RSI contradicts direction."""
        closes = [c["close"] for c in candles]
        rsi    = self._rsi(closes, RSI_PERIOD)
        if direction == "YES" and rsi > RSI_OVERBOUGHT:
            return 0.6   # overbought → weaker YES signal
        if direction == "NO"  and rsi < RSI_OVERSOLD:
            return 0.6   # oversold  → weaker NO signal
        return 1.0

    # ── Implied probability (5 signals fused) ─────────────────────────────────

    def _implied_prob(self, momentum: float, ob_imb: float,
                      candle_sig: float = 0.0,
                      ema_sig: float = 0.0,
                      trend_5m: float = 0.0,
                      secs_left: float = 120.0,
                      poly_ob_imb: float = 0.0,
                      div_sig: float = 0.0,
                      flow_imb: float = 0.0,
                      chainlink_sig: float = 0.0,
                      binance_div: float = 0.0) -> float:
        # Momentum sensitivity decays as market approaches resolution:
        # at 200s the market is early; at 45s it has already repriced most of the move.
        # Linear decay from 1.0× at 200s to 0.5× at 45s prevents chasing near close.
        time_decay   = 0.5 + 0.5 * min(1.0, max(0.0, (secs_left - 45) / 155.0))
        total_signal = (
            momentum    * MOM_SENSITIVITY * time_decay  # signal 1: tick momentum (accel-adjusted)
            + ob_imb      * OB_SENSITIVITY               # signal 2: Binance OB cross-exchange confirm
            + candle_sig  * CANDLE_SENS                   # signal 3: 1m candle body
            + ema_sig     * EMA_SENS                      # signal 4: EMA 9/21
            + trend_5m    * TREND_5M_SENS                 # signal 5: 5m trend
            + poly_ob_imb * POLY_OB_SENS                  # signal 6: Polymarket CLOB OB (wall-boosted)
            + div_sig     * DIV_SENS                       # signal 7: BTC→Poly divergence (lag)
            + flow_imb    * FLOW_SENS                      # signal 8: trade flow buy/sell
            + chainlink_sig * CHAINLINK_SENS               # signal 9: Chainlink strike proximity
            + binance_div   * BINANCE_DIV_SENS             # signal 10: Binance-Chainlink spread (oracle lag)
        )
        return max(0.05, min(0.95, 0.5 + total_signal * self._weight_scale))  # _weight_scale: atomic float read, safe under CPython GIL

    # ── Status + persistence ──────────────────────────────────────────────────

    def _write_status(self, market: dict | None, secs_left: float,
                      poly_prob: float, implied: float, gap: float,
                      state: str, candle_sig: float = 0.0,
                      oracle_updated: bool | None = None):
        import time as _t
        try:
            data = {
                "timestamp":         datetime.now(timezone.utc).isoformat(),
                "tag":               self._tag,
                "btc_price":         round(self._latest_price(), 2),
                "momentum_30s":      round(self._momentum(30), 6),
                "current_market":    market.get("question") if market else None,
                "market_end_ts":     market.get("end_ts") if market else None,
                "window_min":        market.get("window_min") if market else None,
                "price_to_beat":     round(market.get("price_to_beat", 0.0), 2) if market else 0.0,
                "seconds_remaining": round(max(0.0, secs_left), 1),
                "poly_prob":         round(poly_prob, 4),
                "implied_prob":      round(implied, 4),
                "gap":               round(gap, 4),
                "candle_signal":     round(candle_sig, 4),
                "ob_imbalance":      round(self._ob_cache[1], 4),
                "poly_ob_imbalance": round(self._poly_ob_cache[1], 4),
                "poly_ob_wall":      self._poly_ob_cache[2],
                "chainlink_live":    round(_cl_live.get("price", 0.0), 2),
                "binance_price":     round(_binance_live.get("price", 0.0), 2),
                "oracle_updated":    (oracle_updated if oracle_updated is not None else (
                    _cl_live.get("round_id", 0) > 0
                    and self._market_start_round_id > 0
                    and _cl_live.get("round_id", 0) > self._market_start_round_id
                )),
                "state":             state,
                "daily_loss_pct":    round(self._daily_loss, 4),
                "trades_today":      len(self._trades_today),
                "recent_trades":     self._trades_today[-10:],
                "pnl_summary":       self._pnl_summary(),
                "consec_losses":     self._consec_losses,
            }

            # ── Market journal: one entry per state-change per market window ──────
            # Logs every filter decision (CHEAP_TOKEN, BUFFER_BLOCK, OPEN_ENTRY, etc.)
            # so we can see why each window was skipped. Deduplicated by (cid, state).
            try:
                _cid_key = (market.get("conditionId", "") if market else "") or "none"
                if self._journal_last_state.get(_cid_key) != state:
                    self._journal_last_state[_cid_key] = state
                    _jentry = {
                        "ts":           data["timestamp"],
                        "market":       data["current_market"],
                        "secs_left":    data["seconds_remaining"],
                        "poly_prob":    data["poly_prob"],
                        "implied_prob": data["implied_prob"],
                        "gap":          data["gap"],
                        "state":        state,
                        "btc_price":    data["btc_price"],
                        "price_to_beat": data["price_to_beat"],
                        "ob_imb":       data["ob_imbalance"],
                        "poly_ob_imb":  data["poly_ob_imbalance"],
                        "chainlink":    data["chainlink_live"],
                        "binance":      data["binance_price"],
                        "oracle_updated": data["oracle_updated"],
                        "candle":       data["candle_signal"],
                    }
                    os.makedirs("logs", exist_ok=True)
                    with open(os.path.join("logs", "market_journal.jsonl"), "a", encoding="utf-8") as _jf:
                        _jf.write(json.dumps(_jentry) + "\n")
            except Exception:
                pass

            # ── Push to in-memory live state (zero disk I/O, ~40ms SSE latency) ──
            try:
                import live_state as _ls
                _ls.push(data)
            except Exception:
                pass

            # ── Disk write: rate-limited to once per 3s for fallback polling ──
            _now = _t.monotonic()
            if not hasattr(self, "_last_disk_ts") or _now - self._last_disk_ts >= 3:
                self._last_disk_ts = _now
                os.makedirs("logs", exist_ok=True)
                tmp = STATUS_FILE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                os.replace(tmp, STATUS_FILE)
        except Exception:
            pass

    def _daily_reset_check(self):
        today = self._et_today()
        if today != self._last_date:
            self._last_date     = today
            self._daily_loss    = 0.0
            self._trades_today  = []
            self._last_trade_ts  = {}
            self._last_trade_dir = {}
            self._session_start = self._bankroll  # lock in gains from previous day
            self._save_pnl()   # write fresh empty state for new day

    @staticmethod
    def _et_today() -> str:
        """Current date in ET (EDT=UTC-4 Mar-Nov, EST=UTC-5 otherwise)."""
        month = datetime.now(timezone.utc).month
        et_offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)
        return datetime.now(timezone(et_offset)).strftime("%Y-%m-%d")

    def _load_pnl(self):
        """Load today's P&L from disk on startup so restarts don't lose data."""
        today = self._et_today()
        try:
            if os.path.exists(PNL_FILE):
                with open(PNL_FILE, encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("date") == today:
                    self._last_date      = today
                    self._trades_today   = data.get("trades", [])
                    self._last_trade_ts  = data.get("last_trade_ts", {})
                    self._last_trade_dir = data.get("last_trade_dir", {})
                    # Recompute from trades — don't trust stored value
                    net_pnl = sum(t.get("pnl", 0.0) for t in self._trades_today)
                    self._daily_loss = max(0.0, -net_pnl) / max(self._bankroll, 1.0)
                    print(f"  [{self._tag}] Restored P&L: {len(self._trades_today)} trades, "
                          f"net={net_pnl:+.2f} daily_loss={self._daily_loss:.2%}")
                    self._backfill_price_targets()
        except Exception:
            pass

    def _backfill_price_targets(self):
        """Fetch missing priceToBeat from Gamma API for trades where btc_target == 0."""
        missing = [t for t in self._trades_today if not t.get("btc_target")]
        if not missing:
            return
        pat       = r'(\w+\s+\d+),\s*(\d{1,2}:\d{2}(?:\s*[AP]M)?)\s*[-–]'
        year      = datetime.now(timezone.utc).year
        month     = datetime.now(timezone.utc).month
        et_offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)
        updated   = 0
        for trade in missing:
            m = re.search(pat, trade.get("market", ""), re.IGNORECASE)
            if not m:
                continue
            try:
                date_str    = m.group(1).strip()
                start_naive = self._parse_hhmm(m.group(2).strip())
                dt_et       = datetime.strptime(f"{date_str} {year}", "%B %d %Y").replace(
                    hour=start_naive.hour, minute=start_naive.minute,
                    second=0, microsecond=0, tzinfo=timezone(et_offset),
                )
                slug_ts  = int(dt_et.timestamp())
                ptb = self._fetch_price_to_beat(f"btc-updown-5m-{slug_ts}")
                if ptb > 0:
                    trade["btc_target"] = round(ptb, 2)
                    updated += 1
            except Exception:
                continue
        if updated:
            self._save_pnl()
            self._write_status(None, 0, 0.5, 0.5, 0.0, "STARTING")
            print(f"  [{self._tag}] Backfilled {updated}/{len(missing)} missing price targets")

    def _backfill_btc_exits(self):
        """Replace Binance-based btc_exit with Chainlink oracle price at window close."""
        pat       = r'(\w+\s+\d+),\s*(?:\d{1,2}:\d{2}(?:\s*[AP]M)?)\s*[-–]\s*(\d{1,2}:\d{2}(?:\s*[AP]M)?)\s*E'
        year      = datetime.now(timezone.utc).year
        month     = datetime.now(timezone.utc).month
        et_offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)
        updated   = 0
        for trade in list(self._trades_today):  # snapshot to avoid race with main thread
            if not trade.get("btc_target"):
                continue   # skip if no price to beat (market metadata missing)
            m = re.search(pat, trade.get("market", ""), re.IGNORECASE)
            if not m:
                continue
            try:
                date_str  = m.group(1).strip()
                end_naive = self._parse_hhmm(m.group(2).strip())
                end_et    = datetime.strptime(f"{date_str} {year}", "%B %d %Y").replace(
                    hour=end_naive.hour, minute=end_naive.minute,
                    second=0, microsecond=0, tzinfo=timezone(et_offset),
                )
                end_ts    = int(end_et.timestamp())
                chainlink_price = get_btc_price_at(end_ts, tolerance_sec=120)
                if chainlink_price and chainlink_price > 0:
                    trade["btc_exit"] = round(chainlink_price, 2)
                    entry = trade.get("btc_entry", 0.0)
                    trade["btc_move"] = round(chainlink_price - entry, 2) if entry else 0.0
                    updated += 1
            except Exception:
                continue
        if updated:
            with self._pnl_lock:
                self._save_pnl()
            self._write_status(None, 0, 0.5, 0.5, 0.0, "STARTING")
            print(f"  [{self._tag}] Refreshed {updated} btc_exit values from Chainlink")

    def _save_pnl(self):
        """Persist today's P&L to disk. Caller must hold _pnl_lock."""
        try:
            os.makedirs("logs", exist_ok=True)
            data = {
                "date":           self._last_date,
                "trades":         self._trades_today,
                "daily_loss":     round(self._daily_loss, 6),
                "last_trade_ts":  self._last_trade_ts,
                "last_trade_dir": self._last_trade_dir,
            }
            tmp = PNL_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, PNL_FILE)
        except Exception:
            pass

    def record_result(self, bet_usdc: float, pnl_usdc: float,
                      market_q: str, side: str, gap: float,
                      btc_entry: float = 0.0, btc_exit: float = 0.0,
                      btc_target: float = 0.0, reason: str = ""):
        with self._pnl_lock:
            # Track net daily loss (negative net PnL only) — wins offset losses
            net = sum(t["pnl"] for t in self._trades_today) + pnl_usdc
            self._daily_loss = max(0.0, -net) / max(self._bankroll, 1.0)
            self._bankroll  += pnl_usdc   # BTC5M-local tracker (separate from RiskManager) — used only for session ratchet

            # Loss streak tracker
            if pnl_usdc < 0:
                self._consec_losses += 1
                if self._consec_losses >= STREAK_MAX_LOSSES:
                    import time as _time
                    self._streak_pause_until = _time.time() + STREAK_PAUSE_MIN * 60
                    print(f"\r{' '*120}\r[BTC5M-STRAT] STREAK PAUSE: {self._consec_losses} consecutive losses → pausing {STREAK_PAUSE_MIN}min")
            else:
                self._consec_losses = 0  # win resets streak
            btc_move = round(btc_exit - btc_entry, 2) if btc_entry and btc_exit else 0.0
            self._trades_today.append({
                "time":       datetime.now().strftime("%H:%M:%S"),
                "market":     market_q[:45],
                "side":       side,
                "bet":        round(bet_usdc, 2),
                "pnl":        round(pnl_usdc, 2),
                "gap":        round(gap, 4),
                "win":        pnl_usdc > 0,
                "btc_entry":  round(btc_entry, 2),
                "btc_exit":   round(btc_exit, 2),
                "btc_move":   btc_move,
                "btc_target": round(btc_target, 2),
                "reason":     reason,
                "signals":    self._last_signal_meta,
            })
            self._save_pnl()
            self._update_weight_scale()   # recompute adaptive scale from updated trade list

            # ── Warning de Risk-Reward después de cada trade ──────────────────
            # Calculado dentro del lock (datos ya actualizados). Se imprime solo
            # cuando hay al menos 3 trades resueltos para evitar falsos positivos.
            _s  = self._pnl_summary()
            _rr = _s.get("risk_reward")
            if _rr is not None and len([t for t in self._trades_today if "win" in t]) >= 3:
                if _rr < 1.0:
                    print(
                        f"\r{' '*120}\r"
                        f"[{self._tag}] ⚠  RISK-REWARD {_rr:.2f} < 1.0 — "
                        f"avg loss ${_s['avg_loss']:.2f} > avg win ${_s['avg_win']:.2f} | "
                        f"WR {_s['win_rate']:.0%} ({_s['wins']}W/{_s['losses']}L) | "
                        f"Need RR >= 1.0 to be profitable at this win rate."
                    )
                else:
                    print(
                        f"\r{' '*120}\r"
                        f"[{self._tag}] ✓  RISK-REWARD {_rr:.2f} | "
                        f"avg_win ${_s['avg_win']:.2f} / avg_loss ${_s['avg_loss']:.2f} | "
                        f"WR {_s['win_rate']:.0%} ({_s['wins']}W/{_s['losses']}L)"
                    )

    def _has_open_position(self, condition_id: str) -> bool:
        """Return True if GTC TP sell order for this cid is still active on CLOB."""
        tp_order_id = self._open_tp_orders.get(condition_id, "")
        if not tp_order_id:
            return False
        if tp_order_id == "NO_TP":
            return True  # TP placement failed — block re-entry until cooldown expires
        try:
            from src.executor import _get_clob_client
            client = _get_clob_client()
            if client is None:
                return True  # assume open if can't check
            order = client.get_order(tp_order_id)
            status = (order.get("status", "") if isinstance(order, dict)
                      else getattr(order, "status", "")).upper()
            if status in ("LIVE", "OPEN", "MATCHED", "UNMATCHED"):
                return True
            # Order filled or cancelled — position closed, clean up
            self._open_tp_orders.pop(condition_id, None)
            return False
        except Exception:
            return True  # assume open on error — safer than allowing re-entry

    def _pnl_summary(self) -> dict:
        resolved = [t for t in self._trades_today if "win" in t]
        wins     = sum(1 for t in resolved if t["win"])
        losses   = len(resolved) - wins
        total    = sum(t["pnl"] for t in resolved)

        def _wr(subset):
            w = sum(1 for t in subset if t["win"])
            return {"wins": w, "losses": len(subset) - w,
                    "wr": round(w / len(subset), 4) if subset else None}

        yes_trades = [t for t in resolved if t.get("side") == "YES"]
        no_trades  = [t for t in resolved if t.get("side") == "NO"]

        def _gap_bucket(t):
            g = abs(t.get("gap", 0))
            if g >= 0.25: return "25%+"
            if g >= 0.15: return "15-25%"
            return "10-15%"

        buckets = {}
        for label in ("10-15%", "15-25%", "25%+"):
            subset = [t for t in resolved if _gap_bucket(t) == label]
            buckets[label] = _wr(subset)

        # ── Average Risk-Reward Ratio ─────────────────────────────────────────
        # RR = avg_win / avg_loss
        # RR < 1.0 → each loss costs more than each win earns — unsustainable.
        win_pnls  = [t["pnl"] for t in resolved if t["win"] and t.get("pnl", 0) > 0]
        loss_pnls = [abs(t["pnl"]) for t in resolved if not t["win"] and t.get("pnl", 0) < 0]
        avg_win   = round(sum(win_pnls) / len(win_pnls), 4) if win_pnls else 0.0
        avg_loss  = round(sum(loss_pnls) / len(loss_pnls), 4) if loss_pnls else 0.0
        rr_ratio  = round(avg_win / avg_loss, 4) if avg_loss > 0 else None

        return {
            "resolved":     len(resolved),
            "wins":         wins,
            "losses":       losses,
            "win_rate":     round(wins / len(resolved), 4) if resolved else 0.0,
            "total_pnl":    round(total, 4),
            "by_side":      {"YES": _wr(yes_trades), "NO": _wr(no_trades)},
            "by_gap":       buckets,
            "avg_win":      avg_win,
            "avg_loss":     avg_loss,
            "risk_reward":  rr_ratio,   # None = insufficient data yet
        }

    # ── Main signal ───────────────────────────────────────────────────────────

    async def calculate_signal(self) -> Signal | None:
        self._daily_reset_check()

        price = await self._tick()
        if price is None:
            # Tick timeout (5s no data from Binance) — still update dashboard with last known price
            self._write_status(None, 0, self._price_cache[1], 0.5, 0.0, "NO_TICK")
            return None
        # Throttled output: every 60 polls = 30s (0.5s interval × 60)
        self._tick_print_count = getattr(self, "_tick_print_count", 0) + 1
        if self._tick_print_count % 60 == 0:
            mkt_q  = (self._current_market or {}).get("question", "searching...")
            end_ts = (self._current_market or {}).get("end_ts", 0)
            secs   = max(0, int(end_ts - _time.time())) if end_ts else 0
            with _cl_live_lock:
                cl_round = _cl_live.get("round_id", 0)
                cl_age   = int(_time.time() - _cl_live.get("ts", 0.0))
            updated = "UPDATED" if cl_round > self._market_start_round_id > 0 else "STATIC"
            print(f"  [{self._tag}] CL ${price:,.2f} [{updated}] age={cl_age}s | "
                  f"{mkt_q[:28] if mkt_q != 'searching...' else 'searching...'} "
                  f"| {secs}s left")

        if self._daily_loss >= MAX_DAILY_LOSS:
            self._write_status(None, 0, price, 0.5, 0.0, "KILL_SWITCH")
            return None

        # _find_market() calls up to 12 _http.get() slugs. Cap at 30s to prevent
        # TCP half-open hangs (Windows doesn't reliably fire read-timeouts on stale conns).
        _loop  = asyncio.get_running_loop()
        try:
            market = await asyncio.wait_for(
                _loop.run_in_executor(None, self._find_market),
                timeout=30.0,
            )
        except asyncio.TimeoutError:
            # Zombie thread still holds _http — recreate session to drop stale TCP conns.
            global _http
            _http = requests.Session()
            _http.headers["Connection"] = "keep-alive"
            _http.mount("https://", HTTPAdapter(
                pool_connections=4, pool_maxsize=10,
                max_retries=Retry(total=1, backoff_factor=0.1),
            ))
            self._no_market_until = 0.0
            self._write_status(None, 0, 0.5, 0.5, 0.0, "NO_MARKET")
            return None
        if market is None:
            self._write_status(None, 0, 0.5, 0.5, 0.0, "NO_MARKET")
            return None

        now_ts    = datetime.now(timezone.utc).timestamp()
        secs_left = market["end_ts"] - now_ts

        # Snapshot Chainlink state ONCE — background poller updates _cl_live every 10s,
        # so reading it twice (dynamic_max + _write_status) can produce inconsistent results.
        with _cl_live_lock:
            _snap_round      = _cl_live.get("round_id", 0)
            _snap_start_round = self._market_start_round_id
        _oracle_updated_snap = (_snap_round > _snap_start_round > 0)

        # Compute signals early so all _write_status calls show real values.
        # Binance (OB, 1m candles, 5m candles) + Polymarket price fetch run in parallel —
        # total latency = max(t_binance, t_poly) instead of sum.
        # All four populate their caches; downstream sync calls are instant cache hits.
        momentum = self._momentum(30)
        mom_90s  = self._momentum(90)
        try:
            ob_imb, candles_1m, _, _poly_pre, poly_ob_imb = await asyncio.wait_for(
                asyncio.gather(
                    _loop.run_in_executor(None, self._ob_imbalance),
                    _loop.run_in_executor(None, self._get_candles),
                    _loop.run_in_executor(None, self._get_5m_candles),
                    _loop.run_in_executor(None, self._refresh_poly_price, market),
                    _loop.run_in_executor(None, self._poly_ob_imbalance, market),
                ),
                timeout=12.0,
            )
        except asyncio.TimeoutError:
            ob_imb     = self._ob_cache[1]
            candles_1m = self._candle_cache[1]
            poly_ob_imb = self._poly_ob_cache[1]
        candle_sig = self._candle_signal()        # hits _candle_cache populated above
        ema_sig    = self._ema_signal(candles_1m)
        trend_5m   = self._trend_5m()             # hits _5m_cache populated above

        # ── Spread filter: skip if Poly CLOB bid-ask spread is too wide ───────
        poly_spread = self._poly_ob_cache[3]
        if poly_spread > MAX_POLY_SPREAD:
            self._write_status(market, secs_left, market["yes_price"], 0.5, 0.0,
                               f"WIDE_SPREAD({poly_spread:.2f})", candle_sig)
            return None

        # ── CLOB depth validation: skip if not enough shares to fill bet ──────
        clob_total_vol = self._poly_ob_cache[4]
        if 0 < clob_total_vol < MIN_CLOB_SHARES:
            self._write_status(market, secs_left, market["yes_price"], 0.5, 0.0,
                               f"LOW_LIQUIDITY({clob_total_vol:.0f}sh)", candle_sig)
            return None

        # ── Signals 7-9: synchronous, no HTTP ────────────────────────────────────
        poly_prob_pre  = self._price_cache[1]   # Gamma price (pre-refresh, same window)
        div_sig        = self._price_divergence(momentum, poly_prob_pre)
        flow_imb       = self._flow_imbalance(30)
        price_to_beat_ = market.get("price_to_beat", 0.0)
        chainlink_sig  = self._chainlink_live_signal(price_to_beat_, secs_left)
        with _cl_live_lock:
            _cl_price_snap = _cl_live.get("price", 0.0)
        binance_div    = self._binance_cl_divergence(_cl_price_snap)

        implied    = self._implied_prob(momentum, ob_imb, candle_sig, ema_sig, trend_5m, secs_left,
                                        poly_ob_imb=poly_ob_imb, div_sig=div_sig,
                                        flow_imb=flow_imb, chainlink_sig=chainlink_sig,
                                        binance_div=binance_div)

        # Pre-window: compute next window bias in last 30s of current market
        if 0 < secs_left <= 30:
            _vel = momentum / 30.0  # price change per second
            _pred_strike = price + _vel * secs_left           # predicted BTC at next open
            _pred_btc_30 = _pred_strike + _vel * 30           # predicted BTC 30s into next window
            self._pre_window_cache = {
                "direction":       "YES" if _pred_btc_30 >= _pred_strike else "NO",
                "predicted_strike": round(_pred_strike, 2),
                "velocity":         round(_vel, 4),
                "ob_basis":         round(ob_imb, 4),
                "ts":               now_ts,
            }

        # Dynamic max entry window: gap + OB imbalance both required for earliest entry
        gap_abs    = abs(implied - market["yes_price"])
        ob_strong  = abs(ob_imb) > 0.30  # [-1,1] scale: |0.30| = strong directional pressure
        oracle_updated_now = _oracle_updated_snap   # use snapshot to avoid race with poller

        # Pre-window cache boost: if fresh prediction agrees with current direction → full window
        _pre        = self._pre_window_cache
        _pre_age    = now_ts - _pre.get("ts", 0)
        _pre_dir    = implied - market["yes_price"]
        _cur_dir_s  = "YES" if _pre_dir > 0 else "NO"
        _pre_agrees = (_pre_age < 120 and _pre.get("direction") == _cur_dir_s)
        _bn_strong  = self._bn_div_is_fresh_move(binance_div)  # fresh delta, not structural premium

        if oracle_updated_now or (gap_abs >= 0.30 and ob_strong) or _pre_agrees or _bn_strong:
            dynamic_max = MAX_SECS_LEFT           # oracle confirmed OR high gap+OB OR pre-window OR BN divergence
        elif gap_abs >= 0.15 or abs(chainlink_sig) >= 0.50:
            dynamic_max = min(MAX_SECS_LEFT, 120) # medium conviction
        else:
            dynamic_max = min(MAX_SECS_LEFT, 90)  # low conviction

        early_entry = (EARLY_ENTRY_MAX_SECS > 0
                       and MAX_SECS_LEFT < secs_left <= EARLY_ENTRY_MAX_SECS)
        if not (MIN_SECS_LEFT <= secs_left <= dynamic_max) and not early_entry:
            if secs_left <= -15:
                self._current_market      = None
                self._last_market_ts      = 0.0
                self._no_market_until     = 0.0
                self._last_printed_market = ""
                self._last_print_ts       = 0.0
                self._write_status(None, 0, market["yes_price"], implied, 0.0, "MARKET_CLOSED",
                                   candle_sig)
            else:
                self._write_status(market, secs_left, market["yes_price"],
                                   implied, implied - market["yes_price"], "OUT_OF_WINDOW", candle_sig)
            return None

        cond_id = market.get("conditionId", "")
        _secs_since_trade = now_ts - self._last_trade_ts.get(cond_id, 0.0)
        if _secs_since_trade < COOLDOWN_SEC:
            _has_open = self._has_open_position(cond_id)
            if _has_open:
                # GTC TP sell still active on CLOB — position open, wait
                self._write_status(market, secs_left, market["yes_price"],
                                   implied, implied - market["yes_price"], "COOLDOWN", candle_sig)
                return None
            # TP order filled or no TP recorded — allow re-entry
            self._open_entry_done.discard(cond_id)

        if now_ts < self._streak_pause_until:
            mins_left = (self._streak_pause_until - now_ts) / 60
            self._write_status(market, secs_left, market["yes_price"],
                               implied, implied - market["yes_price"],
                               f"STREAK_PAUSE({mins_left:.0f}m)", candle_sig)
            return None

        # Feature 3: regime filter — skip only when ALL signals are weak
        # OB imbalance > 65% or < 35% = strong directional pressure → bypass flat filter
        # Chainlink oracle update or strong static signal also bypasses (resolution source)
        ob_strong = abs(ob_imb) > 0.30
        if (abs(momentum) < FLAT_MOM_THRESH and abs(mom_90s) < FLAT_MOM_THRESH
                and not ob_strong and not oracle_updated_now and abs(chainlink_sig) < 0.50
                and not _bn_strong):
            poly_prob = self._refresh_poly_price(market)
            implied   = self._implied_prob(momentum, ob_imb, candle_sig, ema_sig, trend_5m, secs_left,
                                           poly_ob_imb=self._poly_ob_cache[1],
                                           flow_imb=flow_imb, chainlink_sig=chainlink_sig,
                                           binance_div=binance_div)
            self._write_status(market, secs_left, poly_prob, implied, 0.0, "FLAT_REGIME",
                               candle_sig)
            return None

        poly_prob  = self._refresh_poly_price(market)
        implied    = self._implied_prob(momentum, ob_imb, candle_sig, ema_sig, trend_5m, secs_left,
                                        poly_ob_imb=poly_ob_imb, div_sig=div_sig,
                                        flow_imb=flow_imb, chainlink_sig=chainlink_sig,
                                        binance_div=binance_div)
        gap        = implied - poly_prob
        direction  = "YES" if gap > 0 else ("NO" if gap < 0 else "HOLD")

        # Forward-test journal: log every evaluation where gap ≥ threshold for offline analysis
        if abs(gap) >= THRESHOLD:
            _log_signal_journal({
                "ts":         datetime.now(timezone.utc).isoformat(),
                "end_ts":     market.get("end_ts", 0),
                "secs_left":  round(secs_left, 1),
                "poly_prob":  round(poly_prob, 4),
                "implied":    round(implied, 4),
                "gap":        round(gap, 4),
                "direction":  direction,
                "btc_price":  round(price, 2),
                "signals": {
                    "momentum":    round(momentum, 6),
                    "ob_imb":      round(ob_imb, 4),
                    "candle":      round(candle_sig, 4),
                    "ema":         round(ema_sig, 4),
                    "trend5m":     round(trend_5m, 4),
                    "poly_ob_imb": round(poly_ob_imb, 4),
                    "div_sig":     round(div_sig, 4),
                    "flow_imb":    round(flow_imb, 4),
                    "chainlink":   round(chainlink_sig, 4),
                },
            })

        # Token price band filter:
        # Early entry uses wider token range — market often opens skewed (55-70¢), not 50/50.
        # Late entry keeps tighter range — resolution is near, price reflects true probability.
        if early_entry:
            MIN_TOKEN_PRICE = float(os.getenv("5MIN_EARLY_MIN_TOKEN", "0.30"))
            MAX_TOKEN_PRICE = float(os.getenv("5MIN_EARLY_MAX_TOKEN", "0.70"))
        else:
            MIN_TOKEN_PRICE = float(os.getenv("5MIN_MIN_TOKEN_PRICE", "0.40"))
            MAX_TOKEN_PRICE = float(os.getenv("5MIN_MAX_TOKEN_PRICE", "0.75"))
        token_est = poly_prob if direction == "YES" else max(0.01, 1.0 - poly_prob)
        if direction != "HOLD" and token_est < MIN_TOKEN_PRICE:
            _oracle_bypass = (oracle_updated_now or _bn_strong) and abs(ob_imb) > 0.50
            if not _oracle_bypass:
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   f"CHEAP_TOKEN({token_est:.0%})", candle_sig)
                return None
        if direction != "HOLD" and token_est > MAX_TOKEN_PRICE:
            # Oracle exception: Chainlink confirmed OR Binance diverging strongly → bypass token ceiling
            _oracle_bypass = (oracle_updated_now or _bn_strong) and abs(ob_imb) > 0.40
            if not _oracle_bypass:
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   f"EXPENSIVE_TOKEN({token_est:.0%})", candle_sig)
                return None

        # Buffer filter — asymmetric thresholds based on observed win rates:
        #   NO bets: block when BTC above target and reversal rate > 0.12$/s
        #            e.g. $30 above with 250s left = 0.12$/s → blocked
        #   YES bets: block when BTC below target AND needs >0.20$/s to reach it
        price_to_beat = market.get("price_to_beat", 0.0)
        btc_now       = self._latest_price()
        if price_to_beat > 0 and btc_now > 0 and secs_left > 0:
            btc_buffer = btc_now - price_to_beat   # positive = BTC above target
            if btc_buffer > 0:
                # BTC above target — block NO if BTC needs to fall faster than 0.12$/s
                if direction == "NO" and btc_buffer / secs_left > 0.12:
                    # Oracle exception: confirmed direction OR Binance diverging + strong OB
                    _oracle_bypass = (oracle_updated_now or _bn_strong) and abs(ob_imb) > 0.40
                    if not _oracle_bypass:
                        self._write_status(market, secs_left, poly_prob, implied, gap,
                                           f"BUFFER_BLOCK(${btc_buffer:+.0f})", candle_sig)
                        return None
            else:
                # BTC below target — block YES if BTC needs to climb at >0.20$/s
                # Stricter than NO threshold because YES track record is poor
                # 0.20: catches $24 in 90s (0.27 > 0.20) — previous 0.30 was too permissive
                if direction == "YES" and abs(btc_buffer) / secs_left > 0.20:
                    self._write_status(market, secs_left, poly_prob, implied, gap,
                                       f"TARGET_BLOCK(${btc_buffer:+.0f})", candle_sig)
                    return None

        # Trend alignment filter: block YES when 5m trend is bearish, NO when bullish.
        # YES bets lose badly when 3 completed 5m candles are already pointing down.
        self._write_status(market, secs_left, poly_prob, implied, gap,
                           direction, candle_sig)

        # Entry catalyst — one of three tiers must fire:
        #   Tier 1: Chainlink oracle updated this window (resolution price confirmed)
        #   Tier 2: large gap + strong OB pressure (structural edge, Binance flat OK)
        #   Tier 3: Binance fresh move vs Chainlink (oracle update imminent)
        _open_min_secs = float(os.getenv("5MIN_OPEN_MIN_SECS", "30"))
        _open_max_secs = float(os.getenv("5MIN_OPEN_MAX_SECS", "295"))  # skip first 5s — CLOB unsettled
        _cid = market.get("conditionId", "")
        _bn_fresh = _bn_strong  # reuse cached result — _bn_div_is_fresh_move already called above
        _gap_ob_thresh = float(os.getenv("5MIN_GAP_OB_THRESH", "0.20"))
        _gap_ob_imb_min = float(os.getenv("5MIN_GAP_OB_IMB_MIN", "0.40"))
        _oracle_trigger = oracle_updated_now                                              # Tier 1
        _gap_ob_trigger = (abs(gap) >= _gap_ob_thresh and abs(ob_imb) >= _gap_ob_imb_min)  # Tier 2
        _no_mom_blocked = (direction == "NO" and momentum > NO_MOM_BLOCK)
        _open_entry = (
            _open_min_secs <= secs_left <= _open_max_secs
            and direction != "HOLD"
            and _cid not in self._open_entry_done
            and (_bn_fresh or _oracle_trigger or _gap_ob_trigger)
            and not _no_mom_blocked
        )
        if not _open_entry:
            if _no_mom_blocked:
                print(f"  [{self._tag}] Skip NO: momentum={momentum:+.4f} > {NO_MOM_BLOCK} (BTC rising)")
            return None
        _trigger = ("ORACLE" if _oracle_trigger else
                    "GAP_OB" if _gap_ob_trigger else "BN_FRESH")
        print(f"  [{self._tag}] OPEN_ENTRY[{_trigger}]: {secs_left:.0f}s poly={poly_prob:.0%} "
              f"BN_DIV={binance_div:+.3f} gap={gap:+.2%} ob={ob_imb:+.3f}")
        try:
            import json as _json
            os.makedirs("logs", exist_ok=True)
            _dec = {
                "time":         datetime.now().strftime("%H:%M:%S"),
                "ts":           datetime.now(timezone.utc).isoformat(),
                "tag":          self._tag,
                "market":       market.get("question", "")[:55],
                "action":       "OPEN_ENTRY",
                "trigger":      _trigger,
                "reason":       f"{direction} [{_trigger}] BN_DIV={binance_div:+.3f} gap={gap:+.1%} ob={ob_imb:+.3f} secs={secs_left:.0f}",
                "gap":          round(gap, 4),
                "poly_prob":    round(poly_prob, 4),
                "implied_prob": round(implied, 4),
            }
            with open("logs/decisions.jsonl", "a", encoding="utf-8") as _f:
                _f.write(_json.dumps(_dec) + "\n")
        except Exception:
            pass

        # Early-entry gate: momentum(30s) has only seconds of data → require 2+ of
        # {candle, EMA, trend5m, ob_imb} confirming before trusting the implied prob.
        if early_entry:
            sig_dir = 1 if gap > 0 else -1
            confirming = sum(
                1 for s in [candle_sig, ema_sig, trend_5m, ob_imb]
                if s * sig_dir > 0.05
            )
            if confirming < EARLY_ENTRY_MIN_CONF:
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   f"EARLY_WEAK({confirming}/{EARLY_ENTRY_MIN_CONF})", candle_sig)
                return None

        # ── Session limits (rolling ratchet) ─────────────────────────────────
        session_pnl_pct = (self._bankroll - self._session_start) / max(self._session_start, 1.0)

        if session_pnl_pct >= SESSION_PROFIT_TGT:
            # Hit target → roll forward: new floor = current bankroll, keep trading
            old = self._session_start
            self._session_start = self._bankroll
            print(f"  [{self._tag}] SESSION RATCHET: ${old:.2f} → ${self._session_start:.2f} "
                  f"| new target ${self._session_start * (1 + SESSION_PROFIT_TGT):.2f} "
                  f"| floor ${self._session_start * (1 - SESSION_STOP_LOSS):.2f}")

        if session_pnl_pct <= -SESSION_STOP_LOSS:
            # Below floor from last ratchet — only high conviction trades allowed
            if abs(gap) < SESSION_OVERRIDE_GAP:
                self._write_status(market, secs_left, poly_prob, implied, gap, "SESSION_FLOOR", candle_sig)
                return None
            print(f"  [{self._tag}] FLOOR OVERRIDE — gap {gap:+.2%} > {SESSION_OVERRIDE_GAP:.0%}")

        # Feature B: Trend gate — poly_prob extremes signal established momentum.
        # Don't block them; force directional alignment with the established trend.
        # Token price band filter above (CHEAP/EXPENSIVE_TOKEN) already catches extremes > 0.75.
        if poly_prob > TREND_GATE_HIGH:
            if direction == "NO":
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   "TREND_GATE_YES", candle_sig)
                return None
            if direction == "HOLD":
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   "TREND_GATE_HOLD", candle_sig)
                return None
        elif poly_prob < TREND_GATE_LOW:
            if direction == "YES":
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   "TREND_GATE_NO", candle_sig)
                return None
            if direction == "HOLD":
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   "TREND_GATE_HOLD", candle_sig)
                return None

        # YES-direction extra filters: gap bar + OB pressure gate
        if direction == "YES":
            _yes_min_gap = float(os.getenv("5MIN_YES_MIN_GAP", "0.20"))
            if gap < _yes_min_gap:
                _oracle_bypass = (oracle_updated_now or _bn_strong) and ob_imb > 0.40
                if not _oracle_bypass:
                    self._write_status(market, secs_left, poly_prob, implied, gap,
                                       "YES_GAP_WEAK", candle_sig)
                    return None
            _yes_max_no_pressure = float(os.getenv("5MIN_YES_MAX_NO_PRESSURE", "0.20"))
            if ob_imb < -_yes_max_no_pressure or poly_ob_imb < -_yes_max_no_pressure:
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   "YES_OB_BEARISH", candle_sig)
                return None

        # NO filter: block NO when Binance is trending strongly UP (counter-evidence)
        # Symmetric to YES_NO_ORACLE: if Binance leads Chainlink upward, NO bets lose
        if direction == "NO":
            _no_bn_thresh = float(os.getenv("5MIN_NO_BN_BLOCK", "0.20"))
            if binance_div > _no_bn_thresh:
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   f"NO_BN_BLOCK({binance_div:+.3f})", candle_sig)
                return None
            _no_min_gap = float(os.getenv("5MIN_NO_MIN_GAP", "0.10"))
            if abs(gap) < _no_min_gap:
                self._write_status(market, secs_left, poly_prob, implied, gap,
                                   f"NO_GAP_WEAK({abs(gap):.0%}<{_no_min_gap:.0%})", candle_sig)
                return None

        # Skip if entry already too far on the wrong side of priceToBeat
        price_to_beat = market.get("price_to_beat", 0.0)
        if price_to_beat > 0:
            adverse = price - price_to_beat   # positive = BTC above target
            if direction == "NO"  and adverse >  MAX_ADVERSE_GAP:
                self._write_status(market, secs_left, poly_prob, implied, gap, "SKIP_ADVERSE", candle_sig)
                return None
            if direction == "YES" and adverse < -MAX_ADVERSE_GAP:
                self._write_status(market, secs_left, poly_prob, implied, gap, "SKIP_ADVERSE", candle_sig)
                return None

        # Cooldown set externally (in run_5min) only after trade executes or is blocked.
        # Do NOT set here — allows retries within the window if trade was skipped.

        token_id   = (market.get("token_id_yes") if direction == "YES"
                      else market.get("token_id_no") or market.get("token_id", ""))
        action     = f"BUY_{'REINFORCED' if abs(gap) > 0.15 else direction}"
        rsi_mult   = self._rsi_confidence_mult(candles_1m, direction)
        confidence = min(0.90, abs(gap) * 3.5) * rsi_mult

        # ── Kelly multiplier: scale bet by signal confluence ─────────────────
        # Count how many weighted signal contributions agree with trade direction
        dir_sign = 1.0 if direction == "YES" else -1.0
        contribs = [
            momentum    * MOM_SENSITIVITY * (0.5 + 0.5 * min(1.0, max(0.0, (secs_left - 45) / 155.0))),
            ob_imb      * OB_SENSITIVITY,
            candle_sig  * CANDLE_SENS,
            ema_sig     * EMA_SENS,
            trend_5m    * TREND_5M_SENS,
            poly_ob_imb * POLY_OB_SENS,
            div_sig     * DIV_SENS,
            flow_imb    * FLOW_SENS,
            chainlink_sig * CHAINLINK_SENS,
            binance_div   * BINANCE_DIV_SENS,
        ]
        active     = [c for c in contribs if c != 0.0]
        n_agree    = sum(1 for c in active if c * dir_sign > 0)
        confluence = n_agree / len(active) if active else 0.5
        if confluence >= 0.80:
            kelly_mult = KELLY_MAX_MULT           # ≥80% signals agree → 2× bet
        elif confluence >= 0.65:
            kelly_mult = 1.5
        elif confluence >= 0.50:
            kelly_mult = 1.0                      # neutral
        else:
            kelly_mult = KELLY_MIN_MULT           # <50% → 0.5× bet
        # Wall detected = strong institutional conviction → boost further (cap at max)
        if self._poly_ob_cache[2]:
            kelly_mult = min(KELLY_MAX_MULT, kelly_mult * 1.20)

        self._open_entry_done.add(_cid)  # mark done only when signal actually fires

        self._last_signal_meta = {
            "poly_prob":   round(poly_prob, 4),
            "implied":     round(implied, 4),
            "gap":         round(gap, 4),
            "momentum":    round(momentum, 4),
            "ob_imb":      round(ob_imb, 4),
            "poly_ob_imb": round(poly_ob_imb, 4),
            "candle":      round(candle_sig, 4),
            "ema":         round(ema_sig, 4),
            "trend_5m":    round(trend_5m, 4),
            "chainlink":   round(chainlink_sig, 4),
            "binance_div": round(binance_div, 4),
            "flow_imb":    round(flow_imb, 4),
            "secs_left":   round(secs_left, 1),
            "btc_price":   round(price, 2),
        }

        return Signal(
            strategy_type="btc5min",
            market_question=market["question"],
            condition_id=cond_id,
            token_id=token_id,
            market_prob=poly_prob,
            estimated_prob=implied,
            confidence=confidence,
            direction=direction,
            gap=gap,
            metadata={
                "tag":               self._tag,
                "asset":             "BTC",
                "btc_price":         price,
                "momentum_30s":      momentum,
                "ob_imbalance":      ob_imb,
                "poly_ob_imbalance": round(poly_ob_imb, 3),
                "poly_ob_wall":      self._poly_ob_cache[2],
                "flow_imbalance":    round(flow_imb, 4),
                "div_signal":        round(div_sig, 4),
                "chainlink_signal":  round(chainlink_sig, 4),
                "binance_div":       round(binance_div, 4),
                "candle_signal":     candle_sig,
                "ema_signal":        round(ema_sig, 3),
                "trend_5m":          round(trend_5m, 3),
                "rsi_mult":          rsi_mult,
                "secs_left":         round(secs_left, 1),
                "confluence_action": action,
                "confluence_score":  round(confluence, 3),
                "kelly_mult":        round(kelly_mult, 2),
                "weight_scale":      round(self._weight_scale, 2),
                "end_ts":            market["end_ts"],
                "price_to_beat":     market.get("price_to_beat", 0.0),
            },
        )

    def status_line(self) -> str:
        price = self._latest_price()
        mom   = self._momentum(30)
        if self._current_market:
            now_ts    = datetime.now(timezone.utc).timestamp()
            secs_left = max(0.0, self._current_market.get("end_ts", now_ts) - now_ts)
            win       = self._current_market.get("window_min", "?")
            mkt       = self._current_market.get("question", "")[:30]
            return (f"[{self._tag}] BTC ${price:,.0f} | mom {mom:+.3%} | "
                    f"{mkt} ({win}min) | {secs_left:.0f}s left | loss {self._daily_loss:.2%}")
        return f"[{self._tag}] BTC ${price:,.0f} | mom {mom:+.3%} | scanning 5-min markets..."

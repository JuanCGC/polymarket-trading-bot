"""
Crypto strategy: Binance BTC momentum vs Polymarket Up/Down markets.
Detects gap between 60s price momentum and Polymarket implied probability.
"""

import asyncio
from collections import deque
import json
import os
import re
import sys
import requests
import websockets
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from analyzer import analyze, analyze_logic_arbitrage, Analysis, save_audit_log
from strategies.base import BaseStrategy, Signal
from dataclasses import dataclass as _dataclass

@_dataclass
class ConfluenceResult:
    action:      str    # BUY_REINFORCED | BUY | SELL_REINFORCED | SELL | BLOCKED | HOLD
    direction:   str    # YES | NO | HOLD
    final_prob:  float
    confidence:  float
    ai_bias:     str    # Bullish | Bearish | Neutral
    impact_level: str   # CRITICO | ALTO | MEDIO | BAJO | NONE
    reason:      str    # decision log line


def calculate_final_score(
    gap: float,          # momentum implied_prob - poly_prob
    analysis: Analysis,
    poly_prob: float,
    threshold: float = 0.06,
) -> ConfluenceResult:
    """
    Fuse price-gap direction with AI analysis direction.

    Rules:
      CRITICO news + AI has direction → override price gap (fire even if gap < 4%)
      ALTO/CRITICO news + direction contradicts price gap → BLOCK the trade
      Both agree → reinforced signal (higher confidence)
      Price gap only (no news) → standard signal
    """
    event       = analysis.event_analysis
    impact      = event.impact_level if (event and event.event_detected) else "NONE"
    is_critico  = impact == "CRITICO"

    price_dir = "YES" if gap > 0 else ("NO" if gap < 0 else "HOLD")
    ai_dir    = analysis.direction   # from blended Groq+Gemini

    if analysis.estimated_prob > poly_prob + 0.02:
        ai_bias = "Bullish"
    elif analysis.estimated_prob < poly_prob - 0.02:
        ai_bias = "Bearish"
    else:
        ai_bias = "Neutral"

    # ── CRITICO priority override ─────────────────────────────────────────────
    if is_critico and analysis.gemini_used and ai_dir != "HOLD":
        if price_dir != "HOLD" and price_dir != ai_dir:
            # Cross-direction: price gap contradicts CRITICO AI → block (too risky)
            reason = (f"CRITICAL CONTRADICTION: Gap says {price_dir} ({gap:+.2%}) but "
                      f"AI CRITICO says {ai_dir} ({ai_bias}) — blocked for safety")
            return ConfluenceResult("BLOCKED", "HOLD", analysis.estimated_prob,
                                    0.0, ai_bias, impact, reason)
        else:
            # Same direction or price gap negligible → AI takes priority, override threshold
            action = f"{'BUY' if ai_dir == 'YES' else 'SELL'}_CRITICO"
            reason = f"CRITICO override — AI {ai_bias} dominates price gap ({gap:+.2%})"
            return ConfluenceResult(action, ai_dir, analysis.estimated_prob,
                                    analysis.confidence, ai_bias, impact, reason)

    # ── Gap too small (non-CRITICO) → no signal ───────────────────────────────
    if abs(gap) < threshold:
        return ConfluenceResult("HOLD", "HOLD", analysis.estimated_prob,
                                analysis.confidence, ai_bias, impact,
                                f"Gap {gap:+.2%} below threshold — no signal")

    # ── Contradiction filter ──────────────────────────────────────────────────
    # Price says one direction, AI says opposite with high-impact news → BLOCK
    contradicts = (
        price_dir != "HOLD" and ai_dir != "HOLD"
        and price_dir != ai_dir
        and impact in ("ALTO", "CRITICO")
        and analysis.gemini_used
    )
    if contradicts:
        reason = (f"CONTRADICTION: Gap says {price_dir} but AI [{impact}] says {ai_dir} "
                  f"({ai_bias}) — trade blocked")
        return ConfluenceResult("BLOCKED", "HOLD", analysis.estimated_prob,
                                0.0, ai_bias, impact, reason)

    # ── Confluence: directions agree ──────────────────────────────────────────
    final_dir = ai_dir if ai_dir != "HOLD" else price_dir
    if price_dir == ai_dir and ai_dir != "HOLD":
        action = f"{'BUY' if ai_dir == 'YES' else 'SELL'}_REINFORCED"
        reason = (f"CONFLUENCE: Gap {gap:+.2%} + AI {ai_bias} [{impact}] agree — reinforced signal")
    elif ai_dir == "HOLD" or not analysis.gemini_used:
        action = f"{'BUY' if price_dir == 'YES' else 'SELL'}"
        reason = f"Price gap: {gap:+.2%} | AI Bias: {ai_bias} [{impact}] (no AI conviction)"
    else:
        # price gap exists, AI has different direction but not ALTO/CRITICO → warn but allow
        action = f"{'BUY' if price_dir == 'YES' else 'SELL'}"
        reason = (f"Gap {gap:+.2%} | AI Bias: {ai_bias} [{impact}] — mild divergence, following gap")

    return ConfluenceResult(action, final_dir, analysis.estimated_prob,
                            analysis.confidence, ai_bias, impact, reason)

MOMENTUM_WINDOW    = 30    # seconds — shorter window catches 5-min market spikes faster
MARKET_POLL_SEC    = 120
POLY_REFRESH_SEC   = 15
SIGNAL_COOLDOWN_SEC = 300  # min seconds between signals on the same market (matches backtest)
THRESHOLD          = 0.08  # default threshold (price_target markets)
THRESHOLD_UPDOWN   = 0.06  # lower threshold for updown markets (tighter spread, shorter horizon)
PT_SENSITIVITY     = float(os.getenv("CRYPTO_PT_SENS", "5.0"))  # price_target implied prob shift per 1% momentum
# Per-asset updown threshold overrides. Raised from 4% — stronger signals only.
THRESHOLD_UPDOWN_ASSET: dict[str, float] = {
    "BTC": 0.06,   # raised from 0.04 — fewer but higher quality signals
    "ETH": 0.07,   # raised from 0.05
    "SOL": 0.07,   # raised from 0.05 — noisy asset
    "XRP": 0.06,   # raised from 0.04
}

# UTC hours where price-gap signals are allowed to fire, per asset.
# Calibrated from backtests: BTC/ETH/SOL/XRP 200+ markets each.
# Hours calibrated from 1-year backtest (May 2025 - Sep 2025, 738 markets).
# Logic-arb and CRITICO signals bypass this filter (news is time-independent).
# Override any asset via env: TRADE_HOURS_BTC, TRADE_HOURS_ETH, etc.
_DEFAULT_HOURS: str = "0,1,2,3,4,12,19,20,21,22,23"

_ASSET_ALLOWED_HOURS: dict[str, set[int]] = {
    # BTC: EV+ hours from backtest. Best: 22h (71% WR). Avoid 6-9h, 11h, 13-16h, 21h.
    "BTC": {int(h) for h in os.getenv("TRADE_HOURS_BTC", "0,1,2,3,4,5,8,10,12,17,18,19,20,22,23").split(",")},
    # ETH: Very noisy (20 signals/day). Only keep high-confidence hours: 22-23h, 0h, 2h, 11-13h, 16h, 18-21h.
    "ETH": {int(h) for h in os.getenv("TRADE_HOURS_ETH", "0,2,11,12,13,16,18,19,20,21,22,23").split(",")},
    # SOL: Strong direction accuracy (56%) but needs filtering. Keep 0-1h, 4-6h, 9h, 11h, 17-19h, 22-23h.
    "SOL": {int(h) for h in os.getenv("TRADE_HOURS_SOL", "0,1,4,5,6,9,11,17,18,19,22,23").split(",")},
    # XRP: EV+ hours: 0-4h, 12-13h, 15h, 19-22h. Avoid 5-11h, 14h, 16-18h, 23h.
    "XRP": {int(h) for h in os.getenv("TRADE_HOURS_XRP", "0,1,2,3,4,12,13,15,19,20,21,22").split(",")},
}
_FALLBACK_HOURS: set[int] = {int(h) for h in os.getenv("TRADE_HOURS_UTC", _DEFAULT_HOURS).split(",")}


# ── Market discovery ──────────────────────────────────────────────────────────

def _fetch_markets(offset: int = 0) -> list[dict]:
    try:
        r = requests.get(
            "https://gamma-api.polymarket.com/markets",
            params={
                "active": "true", "closed": "false",
                "limit": 100, "offset": offset,
                "order": "volume", "ascending": "false",  # highest volume first
            },
            timeout=10,
        )
        return r.json()
    except Exception:
        return []


def _extract_target_price(question: str) -> float | None:
    """Extract dollar target from market question. Handles $150k, $150,000, $1m, $79.6k."""
    import re
    m = re.search(r'\$\s*([\d,]+\.?\d*)\s*([km]?)', question.lower())
    if m:
        try:
            val = float(m.group(1).replace(',', ''))
            suffix = m.group(2)
            if suffix == 'k':
                val *= 1_000
            elif suffix == 'm':
                val *= 1_000_000
            return val
        except ValueError:
            pass
    return None


_clob_cache: dict[str, tuple[dict | None, float]] = {}  # key -> (market, timestamp)
CLOB_CACHE_SEC = 3600  # refresh CLOB search once per hour max

def _kw_match(question_lower: str, keywords: list[str]) -> bool:
    """Word-boundary keyword match. Prevents 'sol' from matching 'resolution', 'console', etc."""
    for kw in keywords:
        if re.search(r'\b' + re.escape(kw) + r'\b', question_lower):
            return True
    return False

def _fetch_clob_updown(asset_keywords: list[str]) -> dict | None:
    """
    Search CLOB API for today's/tomorrow's daily Up or Down market.
    Cached for 1h to avoid paginating 30k markets on every poll.
    """
    cache_key = "|".join(sorted(asset_keywords))
    cached_market, cached_ts = _clob_cache.get(cache_key, (None, 0.0))
    now_ts = datetime.now(timezone.utc).timestamp()
    if now_ts - cached_ts < CLOB_CACHE_SEC:
        # Invalidate if cached market already expired
        if cached_market:
            end_str = cached_market.get("endDate", "")
            if end_str:
                try:
                    end_dt = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
                    if end_dt.timestamp() < now_ts:
                        _clob_cache.pop(cache_key, None)  # force re-search
                    else:
                        return cached_market
                except Exception:
                    return cached_market
            else:
                return cached_market
        else:
            return cached_market
    from datetime import timezone as _tz
    today     = datetime.now(_tz.utc)
    tomorrow  = datetime.fromtimestamp(today.timestamp() + 86400, tz=_tz.utc)
    def _fmt(dt):
        return dt.strftime("%B %d").replace(" 0", " ")  # "May 13", "May  4" -> "May 4"
    date_strs = [_fmt(today), _fmt(tomorrow)]

    # Target market format: "[Asset] Up or Down on [Month Day, YYYY]?"
    # e.g. "Bitcoin Up or Down on May 21, 2026?" or "Will ETH be up or down on May 21?"
    # "candle" markets are 5-min candle-pattern markets — excluded (different product).
    _UPDOWN_PHRASES = ("up or down", "higher or lower")

    try:
        candidates: list[dict] = []
        cursor = ""
        for _ in range(300):  # up to 30k markets
            params = {"next_cursor": cursor} if cursor else {}
            r = requests.get("https://clob.polymarket.com/markets", params=params, timeout=10)
            d = r.json()
            batch = d.get("data", [])
            for m in batch:
                q = (m.get("question") or "").lower()
                if not any(ph in q for ph in _UPDOWN_PHRASES):
                    continue
                if not _kw_match(q, asset_keywords):
                    continue
                if "candle" in q:
                    continue
                if not any(ds.lower() in q for ds in date_strs):
                    continue
                tokens    = m.get("tokens") or []
                yes_price = float(tokens[0].get("price", 0.5)) if tokens else 0.5
                cond_id   = m.get("condition_id") or m.get("conditionId", "")
                candidates.append({
                    "question":      m.get("question", ""),
                    "conditionId":   cond_id,
                    "outcomePrices": f'["{yes_price}", "{round(1-yes_price, 4)}"]',
                    "tokens":        tokens,
                    "endDate":       m.get("end_date_iso") or m.get("endDate", ""),
                    "volume":        float(m.get("volume", 0) or 0),
                    "_source":       "clob",
                })
            cursor = d.get("next_cursor", "")
            if not cursor or not batch:
                break
        if candidates:
            candidates.sort(key=lambda x: x["volume"], reverse=True)
            result = candidates[0]
            _clob_cache[cache_key] = (result, datetime.now(timezone.utc).timestamp())
            return result
    except Exception:
        pass
    _clob_cache[cache_key] = (None, datetime.now(timezone.utc).timestamp())
    return None


def _gamma_normalize(m: dict) -> dict:
    """
    Add a 'tokens' array to a gamma-API market dict using clobTokenIds + outcomePrices.
    CLOB markets already have 'tokens'; gamma fallback markets don't.
    Without this, signal.token_id = "" and real orders cannot be placed.
    """
    if m.get("tokens"):
        return m
    try:
        clob_ids = m.get("clobTokenIds", "[]")
        if isinstance(clob_ids, str):
            clob_ids = json.loads(clob_ids)
        prices = m.get("outcomePrices", "[0.5, 0.5]")
        if isinstance(prices, str):
            prices = json.loads(prices)
        m["tokens"] = [
            {"token_id": clob_ids[0] if clob_ids else "",
             "price": float(prices[0]) if prices else 0.5, "outcome": "Yes"},
            {"token_id": clob_ids[1] if len(clob_ids) > 1 else "",
             "price": float(prices[1]) if len(prices) > 1 else 0.5, "outcome": "No"},
        ]
    except Exception:
        m["tokens"] = []
    return m


def find_all_crypto_markets(
    asset_keywords: list[str] | None = None,
) -> list[tuple[dict, str]]:
    """
    Return ALL tradeable markets for an asset: up to one updown + one price_target.
    Each tuple is (market_dict, market_type).
    Updown priority: CLOB daily > gamma updown.
    """
    if asset_keywords is None:
        asset_keywords = ["bitcoin", "btc"]

    all_markets = []
    for offset in range(0, 600, 100):
        batch = _fetch_markets(offset)
        if not batch:
            break
        all_markets.extend(batch)

    results: list[tuple[dict, str]] = []

    # ── 1. updown — CLOB daily first, then gamma fallback ─────────────────────
    clob_daily = _fetch_clob_updown(asset_keywords)
    if clob_daily:
        results.append((clob_daily, "updown"))
    else:
        updown_asset = [
            m for m in all_markets
            if "up or down" in m.get("question", "").lower()
            and _kw_match(m.get("question", "").lower(), asset_keywords)
            and "candle" not in m.get("question", "").lower()
        ]
        if updown_asset:
            updown_asset.sort(key=lambda m: float(m.get("volume", 0) or 0), reverse=True)
            # Normalize gamma market to include tokens array for executor
            results.append((_gamma_normalize(updown_asset[0]), "updown"))
        # No cross-asset fallback: BTC strategy must NOT trade on ETH/SOL markets.
        # If no asset-specific updown market exists, leave updown empty — price_target
        # or logic-arb paths will still fire if there's a relevant signal.

    # ── 2. price_target ───────────────────────────────────────────────────────
    _PT_KEYWORDS = ["hit", "reach", "above", "below", "dip"]
    _PT_EXCLUDE  = ["gta", "world cup", "election", "presidency", "war", "before elon",
                    "before trump", "before fed", "ipo", "merger", "bankruptcy"]
    candidates = []
    for m in all_markets:
        q = m.get("question", "").lower()
        if any(ex in q for ex in _PT_EXCLUDE):
            continue
        if _kw_match(q, asset_keywords) and any(k in q for k in _PT_KEYWORDS):
            target = _extract_target_price(q)
            if target is None:
                continue
            try:
                prices = m.get("outcomePrices", "[]")
                p_list = json.loads(prices) if isinstance(prices, str) else prices
                p = float(p_list[0])
                if 0.05 < p < 0.95:
                    candidates.append((m, target, p))
            except (ValueError, IndexError, json.JSONDecodeError):
                pass
    if candidates:
        # Two-pass stable sort: latest endDate first (more time = better), then closest to 50%
        candidates.sort(key=lambda x: x[0].get("endDate", ""), reverse=True)
        candidates.sort(key=lambda x: abs(x[2] - 0.5))
        results.append((_gamma_normalize(candidates[0][0]), "price_target"))

    return results


def _parse_prob(market: dict) -> float:
    try:
        prices = market.get("outcomePrices", "[]")
        p_list = json.loads(prices) if isinstance(prices, str) else prices
        return float(p_list[0])
    except Exception:
        return 0.5


def _refresh_prob(market: dict) -> float:
    try:
        if market.get("_source") == "clob":
            # CLOB market — refresh via CLOB token prices
            cid = market.get("conditionId", "")
            r = requests.get(
                f"https://clob.polymarket.com/markets/{cid}", timeout=5
            )
            data = r.json()
            tokens = data.get("tokens") or []
            if tokens:
                return float(tokens[0].get("price", 0.5))
        else:
            cid = market.get("conditionId") or market.get("id")
            if cid:
                r = requests.get(
                    f"https://gamma-api.polymarket.com/markets/{cid}", timeout=5
                )
                data = r.json()
                prices = data.get("outcomePrices", [])
                p_list = json.loads(prices) if isinstance(prices, str) else prices
                if p_list:
                    return float(p_list[0])
    except Exception:
        pass
    return _parse_prob(market)


# ── Price tracker ─────────────────────────────────────────────────────────────

class PriceTracker:
    def __init__(self, window_sec: int | None = None):
        self._window = window_sec or MOMENTUM_WINDOW
        # maxlen=200 caps memory at 2× worst-case tick burst (20 tps × 30s window).
        # popleft() handles time-based expiry; maxlen is a safety bound only.
        self._prices: deque[tuple[float, float]] = deque(maxlen=200)

    def add(self, price: float):
        now = datetime.now(timezone.utc).timestamp()
        self._prices.append((now, price))
        cutoff = now - self._window
        while self._prices and self._prices[0][0] < cutoff:
            self._prices.popleft()

    def momentum(self) -> float:
        if len(self._prices) < 2:
            return 0.0
        return (self._prices[-1][1] - self._prices[0][1]) / self._prices[0][1]

    def latest(self) -> float:
        return self._prices[-1][1] if self._prices else 0.0

    def ready(self) -> bool:
        return len(self._prices) >= 5

    def regime(self) -> tuple[str, float]:
        """
        Detect market regime using ADX-style trend strength + volatility.
        Regime-detection skill: for large-cap crypto use 50-100 bar lookback.

        Returns (regime, confidence_multiplier):
          trending_up   → 1.15  (momentum confirms YES trades)
          trending_down → 1.15  (momentum confirms NO trades)
          high_vol_ranging → 0.70  (chaotic — reduce hard)
          ranging       → 0.85  (flat market — momentum less reliable)
          neutral       → 1.00
        """
        if len(self._prices) < 20:
            return "neutral", 1.0
        prices = [p for _, p in self._prices]
        n = len(prices)

        # ADX proxy window: regime-detection skill recommends 50-100 bars for large-cap
        # crypto daily markets. At ~1 tick/s, 300 ticks ≈ 5 minutes — filters noise.
        # 20-tick (20s) window is microstructure noise for daily Up/Down markets.
        adx_size  = min(300, max(20, n // 3))
        adx_win   = prices[-adx_size:]
        lo, hi    = min(adx_win), max(adx_win)
        if lo == 0:
            return "neutral", 1.0
        total_range_pct = (hi - lo) / lo
        net_move        = (adx_win[-1] - adx_win[0]) / adx_win[0]

        # Volatility percentile: compare current 20-tick range vs rolling 20-tick history
        # (fixed 20-tick scale for fair relative comparison across all n)
        if n >= 50:
            cur_range = (max(prices[-20:]) - min(prices[-20:])) / (min(prices[-20:]) or 1)
            hist_ranges = [(max(prices[i:i+20]) - min(prices[i:i+20])) / (min(prices[i:i+20]) or 1)
                           for i in range(0, n - 20, 5)]
            vol_rank = sum(1 for r in hist_ranges if r < cur_range) / len(hist_ranges) if hist_ranges else 0.5
        else:
            vol_rank = 0.5

        # Trend strength: ADX proxy = |net_move| / total_range (directional efficiency)
        # 1.0 = perfectly trending, 0.0 = fully mean-reverting
        adx_proxy = abs(net_move) / total_range_pct if total_range_pct > 0 else 0.0

        # Four-quadrant classification (regime-detection skill)
        high_vol = vol_rank > 0.70
        trending = adx_proxy > 0.55  # >55% of range is directional

        if high_vol and not trending:
            return "high_vol_ranging", 0.70   # chaotic — reduce hard

        if trending:
            direction = "trending_up" if net_move > 0 else "trending_down"
            mult = 1.15 if not high_vol else 1.05  # tone down in volatile trends
            return direction, mult

        if total_range_pct < 0.0010:  # < 0.10% range → dead market
            return "ranging", 0.85

        return "neutral", 1.0


def _momentum_to_prob(momentum: float, sensitivity: float = 20.0) -> float:
    """
    Linear model: +1% momentum → implied prob shift.
    BTC/ETH/SOL default sensitivity=20 (+1% mom → 70% prob).
    XRP uses sensitivity=30 (more volatile asset, wider swing per % move).
    Clamped [0.05, 0.95].
    """
    return max(0.05, min(0.95, 0.5 + momentum * sensitivity))


# ── Strategy class ────────────────────────────────────────────────────────────

class CryptoStrategy(BaseStrategy):
    """
    Connects to Binance WebSocket for a given symbol, polls Polymarket for
    matching Up/Down markets, returns Signal when momentum-implied prob
    diverges from Polymarket price or logic arb fires.

    symbol:     Binance stream symbol, e.g. "BTCUSDT", "ETHUSDT", "SOLUSDT"
    asset_name: Short name for display and market search, e.g. "BTC", "ETH", "SOL"
    asset_keywords: Polymarket search terms, e.g. ["bitcoin", "btc"]
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        asset_name: str = "BTC",
        asset_keywords: list[str] | None = None,
        momentum_sensitivity: float = 20.0,
    ):
        self.symbol               = symbol
        self.asset_name           = asset_name
        self.asset_keywords       = asset_keywords or [asset_name.lower()]
        self._tag                 = f"{asset_name}-STRAT"
        self._momentum_sensitivity = momentum_sensitivity
        self._tracker = PriceTracker()
        self._regime_tracker = PriceTracker(window_sec=1800)  # 30-min window: regime-detection skill recommends 50-100 bars for large-cap crypto daily markets
        self._markets: list[tuple[dict, str]] = []   # [(market_dict, market_type), ...]
        self._probs:   dict[str, float] = {}         # conditionId -> poly probability
        self._last_prob_refresh: dict[str, float] = {}  # conditionId -> last refresh ts
        self._last_signal_ts:   dict[str, float] = {}   # conditionId -> last signal ts (cooldown)
        self._last_market_search: float = 0.0
        self._ws = None
        self._pending_news: list[str] = []
        self._pending_logic_news: list[tuple[str, datetime]] = []
        self._news = None

    def set_news_monitor(self, news):
        self._news = news

    def inject_news(self, news_text: str, published_at: datetime | None = None):
        """
        Feed a news headline to Gemini analysis queues.
        - _pending_news: normal price-gap path (Groq+Gemini blend)
        - _pending_logic_news: logic arb path — uses RSS published_at so age check
          measures real article age, not injection latency. Falls back to now() if
          published_at is missing (e.g. manually injected news).
        """
        ts = published_at if published_at is not None else datetime.now(timezone.utc)
        self._pending_news.append(news_text)
        self._pending_logic_news.append((news_text, ts))

    def _check_logic_arbitrage(self, current_price: float) -> "Signal | None":
        """
        News-driven logic arbitrage path — independent of price momentum.
        Processes the most recent queued headline through correlation map + Gemini.
        Triggers a trade signal if |logical_prob - market_prob| >= 10%, even with
        zero price movement, because the market hasn't yet priced in the macro event.

        Max latency: 60s. Gaps beyond that are likely already closed by faster bots.
        """
        if not self._pending_logic_news or not self._markets:
            return None

        # Logic arb uses primary market: updown preferred (not near-resolved), else price_target
        primary = None
        for m, t in self._markets:
            prob = self._probs.get(m.get("conditionId", ""), 0.5)
            if t == "updown" and 0.08 < prob < 0.92:
                primary = m
                break
        if primary is None:
            # Fallback to any non-near-resolved market
            for m, t in self._markets:
                prob = self._probs.get(m.get("conditionId", ""), 0.5)
                if 0.08 < prob < 0.92:
                    primary = m
                    break
        if primary is None:
            return None
        primary_prob = self._probs.get(primary.get("conditionId", ""), 0.5)

        news_text, news_ts = self._pending_logic_news[-1]
        self._pending_logic_news.clear()

        whale_sentiment = self._news.get_whale_sentiment(self.asset_name) if self._news else "NEUTRAL"

        result = analyze_logic_arbitrage(
            news_text=news_text,
            news_timestamp=news_ts,
            market_question=primary["question"],
            market_prob=primary_prob,
            target=self.asset_name.lower(),
            whale_sentiment=whale_sentiment,
        )

        if result is None:
            return None
        if result.stale:
            return None  # already logged inside analyze_logic_arbitrage
        _clear = f"\r{' '*120}\r"  # clears status line before any multi-line output
        if not result.triggered:
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"{_clear}\n[LOGIC ARBITRAGE {ts}] {result.correlation_key} matched | "
                  f"gap={result.logic_gap:+.2%} (below {10:.0f}% threshold) — no trade")
            
            if abs(result.logic_gap) >= 0.04:
                save_audit_log(
                    tag=self._tag,
                    market=primary["question"],
                    gap=result.logic_gap,
                    prob=result.logical_prob,
                    action="HOLD",
                    reason=f"Logic gap {result.logic_gap:+.2%} below 10% threshold",
                    ai_bias=result.direction,
                    impact="MACRO"
                )
            return None

        ts = datetime.now().strftime("%H:%M:%S")
        arrow = f"{self.asset_name} rise" if result.direction == "YES" else f"{self.asset_name} drop"
        print(f"{_clear}\n[LOGIC ARBITRAGE {ts}] {result.correlation_desc}")
        print(f"[LOGIC ARBITRAGE] {result.correlation_key} detected; expecting {arrow}. "
              f"Logic Gap: {result.logic_gap:+.2%}")
        print(f"[LOGIC ARBITRAGE] News age: {result.news_age_sec:.0f}s | "
              f"Market: {result.market_prob:.2%} -> Logical: {result.logical_prob:.2%} | "
              f"Conf: {result.confidence:.0%}")
        print(f"[LOGIC ARBITRAGE] {result.reasoning}")

        if abs(result.logic_gap) >= 0.04:
            save_audit_log(
                tag=self._tag,
                market=primary["question"],
                gap=result.logic_gap,
                prob=result.logical_prob,
                action="LOGIC",
                reason=result.reasoning,
                ai_bias=result.direction,
                impact="MACRO"
            )

        tokens   = primary.get("tokens") or []
        token_id = (tokens[0].get("token_id", "") if result.direction == "YES"
                    else tokens[1].get("token_id", "") if len(tokens) > 1 else
                    tokens[0].get("token_id", "") if tokens else "")

        return Signal(
            strategy_type="logic",
            market_question=primary["question"],
            condition_id=primary.get("conditionId", ""),
            token_id=token_id,
            market_prob=primary_prob,
            estimated_prob=result.logical_prob,
            confidence=result.confidence,
            direction=result.direction,
            gap=result.logic_gap,
            metadata={
                "tag":               self._tag,
                "asset":             self.asset_name,
                "btc_price":         current_price,
                "correlation_key":   result.correlation_key,
                "correlation_desc":  result.correlation_desc,
                "logic_gap":         result.logic_gap,
                "news_age_sec":      result.news_age_sec,
                "reasoning":         result.reasoning,
                "is_logic_arb":      True,
            },
        )

    def get_name(self) -> str:
        return "crypto"

    def _record_tick(self, price: float, momentum: float, implied: float, gap: float,
                     market: dict | None = None, poly_prob: float = 0.5):
        """Append signal-eligible tick to per-asset JSONL for Phase 2 backtesting."""
        try:
            import json as _j, os as _os
            entry = {
                "ts":       datetime.now(timezone.utc).isoformat(),
                "asset":    self.asset_name,
                "price":    price,
                "poly":     poly_prob,
                "momentum": round(momentum, 6),
                "implied":  round(implied, 4),
                "gap":      round(gap, 4),
                "market":   market["question"][:60] if market else None,
            }
            _os.makedirs("logs", exist_ok=True)
            with open(_os.path.join("logs", f"ticks_{self.asset_name}.jsonl"),
                      "a", encoding="utf-8") as f:
                f.write(_j.dumps(entry) + "\n")
        except Exception:
            pass

    async def connect(self):
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        stream = self.symbol.lower()
        self._ws = await websockets.connect(
            f"wss://stream.binance.com:9443/ws/{stream}@trade",
            ping_interval=None,   # Binance manages keepalive — library pings cause 1008 conflicts
            ping_timeout=None,
        )

    async def disconnect(self):
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

    async def _tick(self) -> float | None:
        """Read one price tick from Binance. Returns price or None on timeout."""
        try:
            raw = await asyncio.wait_for(self._ws.recv(), timeout=5.0)
            if isinstance(raw, bytes):
                await self._ws.pong(raw)
                return None
            data = json.loads(raw)
            if "ping" in data:
                await self._ws.send(json.dumps({"pong": data["ping"]}))
                return None
            return float(data["p"])
        except asyncio.TimeoutError:
            return None

    def _refresh_market(self):
        now = datetime.now(timezone.utc).timestamp()
        if now - self._last_market_search < MARKET_POLL_SEC:
            return
        self._markets = find_all_crypto_markets(self.asset_keywords)
        self._last_market_search = now

        # Prune stale cids so dicts don't accumulate across daily market rotations
        current_cids = {m.get("conditionId", "") for m, _ in self._markets}
        self._probs              = {k: v for k, v in self._probs.items() if k in current_cids}
        self._last_prob_refresh  = {k: v for k, v in self._last_prob_refresh.items() if k in current_cids}

        for market, _ in self._markets:
            cid = market.get("conditionId", "")
            if cid not in self._probs:
                self._probs[cid] = _parse_prob(market)

    def _refresh_prob(self):
        now = datetime.now(timezone.utc).timestamp()
        for market, _ in self._markets:
            cid = market.get("conditionId", "")
            last = self._last_prob_refresh.get(cid, 0.0)
            if now - last > POLY_REFRESH_SEC:
                self._probs[cid] = _refresh_prob(market)
                self._last_prob_refresh[cid] = now

    async def calculate_signal(self) -> Signal | None:
        """
        Read one Binance tick, evaluate ALL active markets, return Signal for
        the market with the largest gap that clears THRESHOLD.
        """
        price = await self._tick()
        if price is None:
            return None

        self._tracker.add(price)
        self._regime_tracker.add(price)
        self._refresh_market()
        self._refresh_prob()

        if not self._markets or not self._tracker.ready():
            return None

        if self._pending_logic_news:
            logic_signal = self._check_logic_arbitrage(price)
            if logic_signal:
                self._pending_news.clear()
                return logic_signal

        allowed = _ASSET_ALLOWED_HOURS.get(self.asset_name, _FALLBACK_HOURS)
        if datetime.now(timezone.utc).hour not in allowed:
            return None

        momentum  = self._tracker.momentum()
        news_text = self._pending_news.pop() if self._pending_news else None
        self._pending_news.clear()

        # ── Compute gap for every active market, pick the best ────────────────
        best_market   = None
        best_mtype    = "none"
        best_prob     = 0.5
        best_gap      = 0.0
        best_implied  = 0.5

        for market, mtype in self._markets:
            cid       = market.get("conditionId", "")
            poly_prob = self._probs.get(cid, 0.5)

            # Skip near-resolved markets — entering against a 95%+ move is too risky
            if poly_prob > 0.92 or poly_prob < 0.08:
                continue

            if mtype == "price_target":
                target_price    = _extract_target_price(market.get("question", ""))
                direction_factor = 1.0 if (target_price is None or target_price > price) else -1.0
                implied = max(0.05, min(0.95,
                    poly_prob + direction_factor * momentum * PT_SENSITIVITY))
            else:
                implied = _momentum_to_prob(momentum, self._momentum_sensitivity)

            gap = implied - poly_prob

            if abs(gap) >= 0.02:
                self._record_tick(price, momentum, implied, gap, market, poly_prob)

            if abs(gap) > abs(best_gap):
                best_market  = market
                best_mtype   = mtype
                best_prob    = poly_prob
                best_gap     = gap
                best_implied = implied

        if best_market is None:
            return None

        # Per-market signal cooldown — prevents spam trades on same market
        best_cid = best_market.get("conditionId", "")
        now_ts   = datetime.now(timezone.utc).timestamp()
        if not news_text and now_ts - self._last_signal_ts.get(best_cid, 0.0) < SIGNAL_COOLDOWN_SEC:
            return None

        if best_mtype == "updown":
            threshold = THRESHOLD_UPDOWN_ASSET.get(self.asset_name, THRESHOLD_UPDOWN)
        else:
            threshold = THRESHOLD
        if not news_text and abs(best_gap) < threshold:
            return None

        analysis   = analyze(
            market_question=best_market["question"],
            market_prob=best_prob,
            btc_price=price,
            momentum_60s=momentum,
            news_text=news_text,
            asset_name=self.asset_name,
        )
        confluence = calculate_final_score(best_gap, analysis, best_prob, threshold)

        if abs(best_gap) >= 0.04:
            save_audit_log(
                tag=self._tag,
                market=best_market["question"],
                gap=best_gap,
                prob=analysis.estimated_prob,
                action=confluence.action,
                reason=confluence.reason,
                ai_bias=confluence.ai_bias,
                impact=confluence.impact_level
            )

        ts = datetime.now().strftime("%H:%M:%S")
        markets_str = " | ".join(
            f"{t}:{self._probs.get(m.get('conditionId',''), 0.5):.0%}"
            for m, t in self._markets
        )
        print(f"\r{' '*120}\r\n[SIGNAL {self._tag} {ts}] [{markets_str}] "
              f"Best gap: {best_gap:+.2%} ({best_mtype}) | "
              f"AI: {confluence.ai_bias} [{confluence.impact_level}] | {confluence.action}")
        if confluence.reason:
            print(f"[SIGNAL {self._tag}] {confluence.reason}")

        if confluence.action in ("HOLD", "BLOCKED"):
            return None

        self._last_signal_ts[best_cid] = now_ts

        # Regime-based adjustment: confidence multiplier + threshold adjustment
        # Hostile regimes raise threshold; favorable regimes lower it (regime-detection skill)
        regime, regime_mult = self._regime_tracker.regime()
        adjusted_confidence = min(0.95, confluence.confidence * regime_mult)
        if regime == "high_vol_ranging":
            # Chaotic — require 50% more gap to fire in this regime
            regime_threshold_adj = threshold * 1.50
            if abs(best_gap) < regime_threshold_adj:
                print(f"[SIGNAL {self._tag}] Regime: {regime} — gap {best_gap:+.2%} below adjusted threshold {regime_threshold_adj:.2%} → skip")
                return None
        if regime != "neutral":
            print(f"[SIGNAL {self._tag}] Regime: {regime} → confidence {confluence.confidence:.0%} × {regime_mult} = {adjusted_confidence:.0%}")

        tokens   = best_market.get("tokens") or []
        token_id = (tokens[0].get("token_id", "") if confluence.direction == "YES"
                    else tokens[1].get("token_id", "") if len(tokens) > 1 else
                    tokens[0].get("token_id", "") if tokens else "")

        return Signal(
            strategy_type="crypto",
            market_question=best_market["question"],
            condition_id=best_market.get("conditionId", ""),
            token_id=token_id,
            market_prob=best_prob,
            estimated_prob=confluence.final_prob,
            confidence=adjusted_confidence,
            direction=confluence.direction,
            gap=best_gap,
            metadata={
                "tag":               self._tag,
                "asset":             self.asset_name,
                "btc_price":         price,
                "momentum_60s":      momentum,
                "market_type":       best_mtype,
                "markets_active":    len(self._markets),
                "reasoning":         confluence.reason,
                "gemini_used":       analysis.gemini_used,
                "gemini_impact":     confluence.impact_level,
                "confluence_action": confluence.action,
                "news_text":         news_text[:100] if news_text else None,
            },
        )

    def _primary_market(self) -> tuple[dict | None, str, float]:
        """Returns (market, mtype, poly_prob) for primary market (updown preferred, skip near-resolved)."""
        for m, t in self._markets:
            if t == "updown":
                prob = self._probs.get(m.get("conditionId", ""), 0.5)
                if 0.08 < prob < 0.92:
                    return m, t, prob
        if self._markets:
            m, t = self._markets[0]
            return m, t, self._probs.get(m.get("conditionId", ""), 0.5)
        return None, "none", 0.5

    def current_probs(self) -> dict:
        primary, mtype, poly_prob = self._primary_market()
        mom   = self._tracker.momentum()
        price = self._tracker.latest()
        if mtype == "price_target" and primary:
            target = _extract_target_price(primary.get("question", ""))
            df     = 1.0 if (target is None or target > price) else -1.0
            implied = max(0.05, min(0.95, poly_prob + df * mom * PT_SENSITIVITY))
        else:
            implied = _momentum_to_prob(mom, self._momentum_sensitivity)
        return {
            "market_prob":  round(poly_prob, 4),
            "implied_prob": round(implied, 4),
            "price":        round(price, 2),
        }

    def status_line(self) -> str:
        price = self._tracker.latest()
        mom   = self._tracker.momentum()
        probs = self.current_probs()
        if not self._markets:
            market_str = "no market"
        elif len(self._markets) == 1:
            m, t = self._markets[0]
            tag  = f"/{t}" if t != "updown" else ""
            market_str = m["question"][:35] + tag
        else:
            parts = []
            for m, t in self._markets:
                prob = self._probs.get(m.get("conditionId", ""), 0.5)
                parts.append(f"{t}@{prob:.0%}")
            market_str = " + ".join(parts)
        return (
            f"[{self._tag}] {self.asset_name} ${price:,.0f} | mom {mom:+.3%} | "
            f"poly {probs['market_prob']:.2%} | implied {probs['implied_prob']:.2%} | [{market_str}]"
        )

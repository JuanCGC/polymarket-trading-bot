"""
Macro strategy: news-only, no WebSocket.
Triggers on FED, CPI, unemployment, and GDP events via injected news headlines.
Uses logic arbitrage path exclusively — correlations + Gemini → probability gap.

No Binance connection. Signal fires when macro news implies Polymarket mispricing.
"""

import asyncio
import json
import os
import sys
import requests
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from analyzer import analyze_logic_arbitrage
from strategies.base import BaseStrategy, Signal

MARKET_POLL_SEC   = 300   # refresh macro market list every 5 min
POLY_REFRESH_SEC  = 30    # refresh market price every 30s
THRESHOLD         = 0.10  # logic arb gap threshold for macro (10%)

# Keywords that make a headline macro-relevant for this strategy
MACRO_KEYWORDS: dict[str, list[str]] = {
    "fed":          ["federal reserve", "fed rate", "fomc", "jerome powell",
                     "rate cut", "rate hike", "dovish", "hawkish", "fed pivot",
                     "quantitative easing", "quantitative tightening"],
    "cpi":          ["cpi", "consumer price index", "core inflation",
                     "inflation rate", "inflation data", "inflation report",
                     "pce", "personal consumption expenditure"],
    "unemployment": ["unemployment", "jobless claims", "nonfarm payroll",
                     "jobs report", "labor market", "job gains", "job losses",
                     "initial claims", "continuing claims"],
    "gdp":          ["gdp", "gross domestic product", "economic growth",
                     "recession", "economic contraction", "q1 gdp", "q2 gdp",
                     "q3 gdp", "q4 gdp"],
}

# Polymarket market search terms per macro type (broad — used for initial fetch)
MACRO_MARKET_SEARCHES: dict[str, list[str]] = {
    "fed":          ["federal reserve", "fed rate", "rate cut", "rate hike",
                     "interest rate", "fomc"],
    "cpi":          ["cpi", "inflation", "consumer price"],
    "unemployment": ["unemployment", "jobless", "nonfarm"],
    "gdp":          ["gdp", "recession", "economic growth"],
}

# Explicit question patterns per type — used to score/rank candidates.
# Target market formats on Polymarket:
#   fed:          "Will the Fed cut/raise/hold rates at the [Month YYYY] FOMC meeting?"
#                 "Will the Fed cut rates by [N] bps at the [Month] meeting?"
#   cpi:          "Will US CPI be above [X]% in [Month YYYY]?"
#                 "Will core CPI exceed [X]% in [Month]?"
#   unemployment: "Will the US unemployment rate be above [X]% in [Month YYYY]?"
#                 "Will nonfarm payrolls exceed [X]k in [Month]?"
#   gdp:          "Will US GDP growth be positive in Q[N] [YYYY]?"
#                 "Will the US enter a recession in [YYYY]?"
MACRO_QUESTION_PATTERNS: dict[str, list[str]] = {
    "fed":          ["fomc", "federal funds", "fed cut", "fed raise", "fed hold",
                     "rate cut at", "rate hike at", "basis point", "fed funds"],
    "cpi":          ["cpi", "consumer price index", "core cpi", "inflation rate",
                     "inflation above", "inflation below"],
    "unemployment": ["unemployment rate", "jobless rate", "nonfarm payroll",
                     "payrolls", "jobs report", "jobs added"],
    "gdp":          ["gdp growth", "gdp contraction", "economic growth", "gdp positive",
                     "gdp negative", "recession in", "q1 gdp", "q2 gdp", "q3 gdp", "q4 gdp"],
}


def _fetch_markets(offset: int = 0) -> list[dict]:
    try:
        r = requests.get(
            "https://gamma-api.polymarket.com/markets",
            params={"active": "true", "closed": "false", "limit": 100, "offset": offset},
            timeout=10,
        )
        return r.json()
    except Exception:
        return []


def _parse_prob(market: dict) -> float:
    try:
        prices = market.get("outcomePrices", "[]")
        p_list = json.loads(prices) if isinstance(prices, str) else prices
        return float(p_list[0])
    except Exception:
        return 0.5


def find_macro_market(macro_type: str) -> tuple[dict | None, float]:
    """
    Search Polymarket for the best active macro market for this event type.

    Scoring: pattern_score (# of MACRO_QUESTION_PATTERNS matched) DESC,
             then volume DESC. Returns highest-scored, highest-volume match
             with a tradeable probability (5%-95%).
    Falls back to any broad keyword match if no pattern-matched candidate exists.
    """
    keywords = MACRO_MARKET_SEARCHES.get(macro_type, [])
    patterns = MACRO_QUESTION_PATTERNS.get(macro_type, [])
    all_markets: list[dict] = []
    for offset in range(0, 500, 100):
        batch = _fetch_markets(offset)
        if not batch:
            break
        all_markets.extend(batch)

    candidates: list[tuple[int, float, dict]] = []  # (pattern_score, volume, market)
    for m in all_markets:
        q = m.get("question", "").lower()
        if not any(k in q for k in keywords):
            continue
        prob = _parse_prob(m)
        if not (0.05 < prob < 0.95):
            continue
        score  = sum(1 for p in patterns if p in q)
        volume = float(m.get("volume") or 0)
        candidates.append((score, volume, m))

    if not candidates:
        return None, 0.5

    # Best = most pattern matches → highest volume tiebreaker
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best = candidates[0][2]
    # Normalize gamma market to add tokens array from clobTokenIds — required for token_id extraction
    if not best.get("tokens"):
        try:
            clob_ids = best.get("clobTokenIds", "[]")
            if isinstance(clob_ids, str):
                clob_ids = json.loads(clob_ids)
            prices = best.get("outcomePrices", "[0.5,0.5]")
            if isinstance(prices, str):
                prices = json.loads(prices)
            best["tokens"] = [
                {"token_id": clob_ids[0] if clob_ids else "", "price": float(prices[0]) if prices else 0.5, "outcome": "Yes"},
                {"token_id": clob_ids[1] if len(clob_ids) > 1 else "", "price": float(prices[1]) if len(prices) > 1 else 0.5, "outcome": "No"},
            ]
        except Exception:
            best["tokens"] = []
    return best, _parse_prob(best)


class MacroStrategy(BaseStrategy):
    """
    Purely news-driven strategy for macro economic events.
    No WebSocket. Waits for FED/CPI/unemployment/GDP news injected by
    news_monitor.py, then uses logic arbitrage to find Polymarket mispricings.

    Each headline is classified by macro_type, which determines which
    Polymarket market to look up and which correlation logic to apply.

    enabled_types: restrict to a subset of {"fed","cpi","unemployment","gdp"}.
                   None = all types enabled (default).
    """

    def __init__(self, enabled_types: set[str] | None = None):
        self._tag                = "MACRO-STRAT"
        self._enabled_types      = enabled_types   # None = all enabled
        self._pending_news: list[tuple[str, str, datetime]] = []
        # each entry: (text, macro_type, published_at)
        self._markets:  dict[str, dict | None]  = {}   # macro_type -> market dict
        self._probs:    dict[str, float]         = {}   # macro_type -> current poly prob
        self._last_market_search: float          = 0.0
        self._last_prob_refresh:  float          = 0.0
        self._news = None

    def set_news_monitor(self, news):
        self._news = news

    def get_name(self) -> str:
        return "macro"

    def _classify(self, text: str) -> str | None:
        """Return macro_type ('fed', 'cpi', 'unemployment', 'gdp') or None."""
        t = text.lower()
        for macro_type, keywords in MACRO_KEYWORDS.items():
            if any(k in t for k in keywords):
                return macro_type
        return None

    def inject_news(self, news_text: str, published_at: datetime | None = None):
        macro_type = self._classify(news_text)
        if not macro_type:
            return
        if self._enabled_types is not None and macro_type not in self._enabled_types:
            return  # filtered out by startup picklist
        ts = published_at if published_at is not None else datetime.now(timezone.utc)
        self._pending_news.append((news_text, macro_type, ts))

    def _refresh_markets(self):
        now = datetime.now(timezone.utc).timestamp()
        if now - self._last_market_search < MARKET_POLL_SEC:
            return
        for macro_type in MACRO_MARKET_SEARCHES:
            m, p = find_macro_market(macro_type)
            self._markets[macro_type] = m
            self._probs[macro_type]   = p
        self._last_market_search = now

    async def calculate_signal(self) -> Signal | None:
        await asyncio.sleep(0.1)

        if not self._pending_news:
            return None

        self._refresh_markets()

        # Process most recent macro headline
        news_text, macro_type, news_ts = self._pending_news[-1]
        self._pending_news.clear()

        market = self._markets.get(macro_type)
        prob   = self._probs.get(macro_type, 0.5)

        if not market:
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"\r{' '*120}\r\n[{self._tag} {ts}] {macro_type.upper()} news received — no open market found")
            return None

        whale_sentiment = self._news.get_whale_sentiment("BTC") if self._news else "NEUTRAL"
        result = analyze_logic_arbitrage(
            news_text=news_text,
            news_timestamp=news_ts,
            market_question=market["question"],
            market_prob=prob,
            whale_sentiment=whale_sentiment,
        )

        if result is None or result.stale or not result.triggered:
            if result and not result.stale and not result.triggered:
                ts = datetime.now().strftime("%H:%M:%S")
                print(f"\r{' '*120}\r\n[{self._tag} {ts}] "
                      f"{macro_type.upper()} | {result.correlation_key} | "
                      f"gap={result.logic_gap:+.2%} below threshold — no trade")
            return None

        # Build signal
        ts = datetime.now().strftime("%H:%M:%S")
        arrow = "rise" if result.direction == "YES" else "drop"
        print(f"\r{' '*120}\r\n[{self._tag} {ts}] {macro_type.upper()} event detected — "
              f"expecting market {arrow}. Logic Gap: {result.logic_gap:+.2%}")
        print(f"[{self._tag}] {result.correlation_key} | "
              f"Market: {result.market_prob:.2%} -> Logical: {result.logical_prob:.2%} | "
              f"News age: {result.news_age_sec:.0f}s")
        print(f"[{self._tag}] {result.reasoning}")

        tokens   = market.get("tokens") or []
        token_id = (tokens[0].get("token_id", "") if result.direction == "YES"
                    else tokens[1].get("token_id", "") if len(tokens) > 1 else
                    tokens[0].get("token_id", "") if tokens else "")

        return Signal(
            strategy_type="macro",
            market_question=market["question"],
            condition_id=market.get("conditionId", ""),
            token_id=token_id,
            market_prob=prob,
            estimated_prob=result.logical_prob,
            confidence=result.confidence,
            direction=result.direction,
            gap=result.logic_gap,
            metadata={
                "tag":              self._tag,
                "macro_type":       macro_type,
                "correlation_key":  result.correlation_key,
                "correlation_desc": result.correlation_desc,
                "logic_gap":        result.logic_gap,
                "news_age_sec":     result.news_age_sec,
                "reasoning":        result.reasoning,
                "is_logic_arb":     True,
                "gemini_impact":    None,
            },
        )

    def status_line(self) -> str:
        active  = [k for k, v in self._markets.items() if v is not None]
        pending = len(self._pending_news)
        enabled = "/".join(sorted(self._enabled_types)).upper() if self._enabled_types else "ALL"
        return (
            f"[{self._tag}] watching: {enabled} | "
            f"markets: {', '.join(active) or 'none'} | "
            f"pending news: {pending}"
        )

"""
Sports strategy: xG model + lineup data vs Polymarket match odds.
Detects mispriced match markets based on pre-match xG estimates.
Timezone-aware: uses local UTC-4/-3 DST offset to
prevent betting on matches that have already kicked off or ended.
"""

import json
import os
import re
import sys
import requests
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from analyzer import analyze_event
from strategies.base import BaseStrategy, Signal

# Local timezone: UTC-4 (standard) / UTC-3 (summer DST Oct-Mar)
MATCH_POLL_SEC = 300        # refresh sports markets every 5 min
THRESHOLD = 0.05            # 5% gap for sports (less noise than crypto)
MIN_MINUTES_BEFORE_KICKOFF = 5   # don't bet within 5 min of kickoff


# ── Local timezone ────────────────────────────────────────────────────────────

def _local_utc_offset() -> int:
    """UTC offset for local timezone. DST (UTC-3): Oct–Mar. Standard (UTC-4): Apr–Sep."""
    month = datetime.now(timezone.utc).month
    return -3 if (month >= 10 or month <= 3) else -4


def now_local() -> datetime:
    """Current datetime in local timezone."""
    tz = timezone(timedelta(hours=_local_utc_offset()))
    return datetime.now(tz)


def is_match_safe_to_bet(kickoff_utc: str) -> tuple[bool, str]:
    """
    Check match hasn't started or finished.
    kickoff_utc: ISO string e.g. '2026-05-13T20:00:00Z'
    Returns (safe, reason).
    """
    try:
        kickoff = datetime.fromisoformat(kickoff_utc.replace("Z", "+00:00"))
        now_utc = datetime.now(timezone.utc)
        minutes_until = (kickoff - now_utc).total_seconds() / 60

        if minutes_until < -120:
            return False, f"match ended ~{abs(int(minutes_until))}min ago (local: {now_local().strftime('%H:%M')})"
        if minutes_until < MIN_MINUTES_BEFORE_KICKOFF:
            return False, f"kickoff in {int(minutes_until)}min — too late to bet safely"
        return True, f"kickoff in {int(minutes_until)}min"
    except Exception as e:
        return False, f"could not parse kickoff time: {e}"


# ── xG model ─────────────────────────────────────────────────────────────────

@dataclass
class MatchData:
    home_team: str
    away_team: str
    home_xg: float         # expected goals for home (pre-match estimate)
    away_xg: float
    kickoff_utc: str       # ISO 8601
    home_lineup_strength: float = 1.0   # 0.5=weakened, 1.0=full, 1.1=strong
    away_lineup_strength: float = 1.0
    news_headlines: list[str] = field(default_factory=list)  # pre-match news for Gemini


def xg_to_win_prob(
    home_xg: float,
    away_xg: float,
    home_strength: float = 1.0,
    away_strength: float = 1.0,
) -> tuple[float, float, float]:
    """
    Poisson-approximated win probabilities from xG values.
    Adjust for lineup strength multipliers.
    Returns (home_win_prob, draw_prob, away_win_prob).
    """
    import math

    adj_home = home_xg * home_strength
    adj_away = away_xg * away_strength

    # Simple Poisson probabilities for 0-6 goals each
    def poisson(lam: float, k: int) -> float:
        return (lam ** k) * math.exp(-lam) / math.factorial(k)

    home_win = 0.0
    draw = 0.0
    away_win = 0.0

    for h in range(7):
        for a in range(7):
            p = poisson(adj_home, h) * poisson(adj_away, a)
            if h > a:
                home_win += p
            elif h == a:
                draw += p
            else:
                away_win += p

    total = home_win + draw + away_win
    return home_win / total, draw / total, away_win / total


# ── Polymarket sports market discovery ───────────────────────────────────────

# Keywords that indicate a match-winner market (vs score / MVP / prop markets).
_SPORTS_WIN_KW  = ("win", "beat", "defeat", "advance", "qualify", "champion", "title")
# Keywords that disqualify a market (crypto, politics, finance noise).
_SPORTS_EXCLUDE = ("bitcoin", "btc", "eth", "crypto", "election", "president",
                   "fed rate", "gdp", "cpi", "nfl draft", "nba draft",
                   "top scorer", "mvp", "hat trick", "yellow card")


def fetch_polymarket_sports_markets(limit: int = 50) -> list[dict]:
    """
    Search Polymarket for active sports match-winner markets.
    Returns list of market dicts sorted by volume DESC.
    Used by the startup picklist to show user which markets are available.
    """
    try:
        markets: list[dict] = []
        for offset in range(0, limit, 100):
            r = requests.get(
                "https://gamma-api.polymarket.com/markets",
                params={"active": "true", "closed": "false",
                        "limit": min(100, limit - offset), "offset": offset,
                        "order": "volume", "ascending": "false"},
                timeout=10,
            )
            batch = r.json()
            if not batch:
                break
            markets.extend(batch)

        results = []
        for m in markets:
            q = m.get("question", "").lower()
            if any(ex in q for ex in _SPORTS_EXCLUDE):
                continue
            if not any(kw in q for kw in _SPORTS_WIN_KW):
                continue
            results.append(m)
        results.sort(key=lambda m: float(m.get("volume") or 0), reverse=True)
        return results
    except Exception:
        return []


def _extract_teams(question: str) -> tuple[str, str]:
    """
    Heuristic extraction of team names from a Polymarket match question.
    Handles: "Will [A] beat [B]?", "Will [A] win against [B]?", "[A] vs [B]".
    Falls back to ("Team A", "Team B") if parse fails.
    """
    q = question.strip()

    # "Will X beat/defeat/win against Y?"
    m = re.search(
        r'Will (.+?) (?:beat|defeat|win(?:\s+against)?)\s+(.+?)[\?$]',
        q, re.IGNORECASE,
    )
    if m:
        return m.group(1).strip(), m.group(2).strip().rstrip("?").strip()

    # "X vs Y" / "X versus Y"
    m = re.search(r'(.+?)\s+(?:vs\.?|versus)\s+(.+?)[\?$]', q, re.IGNORECASE)
    if m:
        t1 = re.sub(r'(?i)^will\s+', '', m.group(1)).strip()
        t2 = m.group(2).strip().rstrip("?").strip()
        return t1, t2

    return "Team A", "Team B"


def find_sports_market(home_team: str, away_team: str) -> dict | None:
    """
    Search Polymarket for a match-winner market by team names.

    Target market format: "Will [Team A] beat/win/defeat [Team B]?"
    Requires both team names AND a win-outcome keyword ("win", "beat", "defeat").
    Falls back to any market containing both team names if no win-framed market found.
    Among candidates, picks highest volume (most liquid).

    """
    _WIN_KEYWORDS = ("win", "beat", "defeat")
    home_l = home_team.lower()
    away_l = away_team.lower()

    candidates_win:     list[dict] = []
    candidates_fallback: list[dict] = []

    search_terms = [f"{home_team} vs {away_team}", home_team, away_team]
    for term in search_terms:
        try:
            r = requests.get(
                "https://gamma-api.polymarket.com/markets",
                params={"q": term, "active": "true", "closed": "false", "limit": 50},
                timeout=10,
            )
            markets = r.json()
            for m in markets:
                q = m.get("question", "").lower()
                if home_l not in q or away_l not in q:
                    continue
                volume = float(m.get("volume") or 0)
                if any(kw in q for kw in _WIN_KEYWORDS):
                    candidates_win.append(m)
                else:
                    candidates_fallback.append(m)
        except Exception:
            continue

    for pool in (candidates_win, candidates_fallback):
        if pool:
            pool.sort(key=lambda m: float(m.get("volume") or 0), reverse=True)
            m = pool[0]
            # Normalize gamma market to add tokens array from clobTokenIds
            if not m.get("tokens"):
                try:
                    clob_ids = m.get("clobTokenIds", "[]")
                    if isinstance(clob_ids, str):
                            clob_ids = json.loads(clob_ids)
                    prices = m.get("outcomePrices", "[0.5,0.5]")
                    if isinstance(prices, str):
                        prices = json.loads(prices)
                    m["tokens"] = [
                        {"token_id": clob_ids[0] if clob_ids else "", "price": float(prices[0]) if prices else 0.5, "outcome": "Yes"},
                        {"token_id": clob_ids[1] if len(clob_ids) > 1 else "", "price": float(prices[1]) if len(prices) > 1 else 0.5, "outcome": "No"},
                    ]
                except Exception:
                    m["tokens"] = []
            return m
    return None


def _parse_prob(market: dict) -> float:
    try:
        prices = market.get("outcomePrices", "[]")
        p_list = json.loads(prices) if isinstance(prices, str) else prices
        return float(p_list[0])
    except Exception:
        return 0.5


# ── Strategy class ────────────────────────────────────────────────────────────

class SportsStrategy(BaseStrategy):
    """
    Sports betting strategy using xG + lineup data.
    Feed match data via queue or direct call to add_match().

    Watched markets: registered via watch_market(). When news_monitor injects
    a headline mentioning a watched team, a MatchData is auto-created with
    neutral xG (1.5 vs 1.5) and Gemini news adjusts the estimate.
    """

    def __init__(self):
        self._pending_matches: list[MatchData] = []
        # (home_team, away_team, kickoff_utc) — populated from picklist
        self._watched: list[tuple[str, str, str]] = []
        self._last_news_ts: dict[str, float] = {}   # home_team → last injection ts

    def get_name(self) -> str:
        return "sports"

    def add_match(self, match: MatchData):
        """Add a match to analyze. Called externally with pre-match data."""
        self._pending_matches.append(match)

    def watch_market(self, home_team: str, away_team: str, kickoff_utc: str = ""):
        """
        Register a match for continuous news monitoring.
        When a news headline mentions either team, a MatchData is auto-created
        with neutral xG (1.5 vs 1.5) and queued for analysis.
        """
        self._watched.append((home_team, away_team, kickoff_utc))
        print(f"  [SPORTS] Watching: {home_team} vs {away_team}")

    def inject_news(self, news_text: str, published_at: datetime | None = None):
        """
        Called by news_monitor for every fresh headline.
        If the headline mentions a watched team, queue a MatchData for analysis.
        Debounced per match: max one injection per 300s.
        """
        import time as _time
        t = news_text.lower()
        for home, away, kickoff in self._watched:
            if home.lower() not in t and away.lower() not in t:
                continue
            now = _time.time()
            key = f"{home}|{away}"
            if now - self._last_news_ts.get(key, 0) < 300:
                continue  # debounce
            self._last_news_ts[key] = now
            ts = kickoff or datetime.now(timezone.utc).isoformat()
            match = MatchData(
                home_team=home,
                away_team=away,
                home_xg=1.5,   # neutral prior — Gemini news adjusts estimate
                away_xg=1.5,
                kickoff_utc=ts,
                news_headlines=[news_text],
            )
            self._pending_matches.append(match)
            break  # one injection per headline

    async def calculate_signal(self) -> Signal | None:
        """
        Process next pending match. Returns Signal if edge found.
        Returns None if no matches queued or no edge.
        """
        if not self._pending_matches:
            return None

        match = self._pending_matches.pop(0)

        # Timezone safety check
        safe, reason = is_match_safe_to_bet(match.kickoff_utc)
        if not safe:
            print(f"[SPORTS] Skipping {match.home_team} vs {match.away_team}: {reason}")
            return None

        # xG model
        home_prob, draw_prob, away_prob = xg_to_win_prob(
            match.home_xg, match.away_xg,
            match.home_lineup_strength, match.away_lineup_strength,
        )

        # Find Polymarket market
        market = find_sports_market(match.home_team, match.away_team)
        if not market:
            print(f"[SPORTS] No Polymarket market found for {match.home_team} vs {match.away_team}")
            return None

        poly_prob = _parse_prob(market)
        market_question = market.get("question", f"{match.home_team} vs {match.away_team}")

        # Determine which team is the YES outcome based on market question wording
        q_lower = market_question.lower()
        home_pos = q_lower.find(match.home_team.lower())
        away_pos = q_lower.find(match.away_team.lower())
        home_is_yes = not (away_pos != -1 and (home_pos == -1 or away_pos < home_pos))

        # Base estimate from xG Poisson model
        estimated_prob = home_prob if home_is_yes else away_prob
        confidence = min(0.85, abs(estimated_prob - poly_prob) * 4)
        gemini_impact = None

        # Gemini news analysis — adjust xG estimate with pre-match news
        if match.news_headlines and os.getenv("GEMINI_API_KEY"):
            combined_news = "\n".join(match.news_headlines[:5])  # max 5 headlines
            event = analyze_event(
                news_text=combined_news,
                market_question=market_question,
            )
            if event and event.event_detected:
                gemini_impact = event.impact_level
                weights = {
                    "BAJO":    (0.80, 0.20),
                    "MEDIO":   (0.55, 0.45),
                    "ALTO":    (0.30, 0.70),
                    "CRITICO": (0.10, 0.90),
                }
                w_xg, w_gemini = weights.get(event.impact_level, (0.55, 0.45))
                estimated_prob = w_xg * (home_prob if home_is_yes else away_prob) + w_gemini * event.estimated_probability
                impact_boost = {"BAJO": 0.0, "MEDIO": 0.05, "ALTO": 0.10, "CRITICO": 0.20}
                confidence = min(0.95, confidence + impact_boost.get(event.impact_level, 0))

        gap = estimated_prob - poly_prob
        if abs(gap) < THRESHOLD:
            return None

        direction = "YES" if gap > 0 else "NO"

        tokens   = market.get("tokens") or []
        token_id = (tokens[0].get("token_id", "") if direction == "YES"
                    else tokens[1].get("token_id", "") if len(tokens) > 1
                    else tokens[0].get("token_id", "") if tokens else "")

        return Signal(
            strategy_type="sports",
            market_question=market_question,
            condition_id=market.get("conditionId", ""),
            token_id=token_id,
            market_prob=poly_prob,
            estimated_prob=round(estimated_prob, 4),
            confidence=round(confidence, 4),
            direction=direction,
            gap=gap,
            metadata={
                "home_team": match.home_team,
                "away_team": match.away_team,
                "home_xg": match.home_xg,
                "away_xg": match.away_xg,
                "home_win_prob": round(home_prob, 4),
                "draw_prob": round(draw_prob, 4),
                "away_win_prob": round(away_prob, 4),
                "kickoff_utc": match.kickoff_utc,
                "time_until_kickoff": reason,
                "paraguay_time": now_local().isoformat(),
                "home_is_yes": home_is_yes,
                "gemini_impact": gemini_impact,
                "news_used": len(match.news_headlines),
            },
        )

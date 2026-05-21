"""
Dual-engine analyzer.
- Groq (llama-3.3-70b): fast price/momentum analysis (~200ms)
- Gemini (gemini-3.1-flash-lite): news/event analysis with structured JSON output

Final probability = weighted blend:
  if news available: 60% Gemini + 40% Groq
  if no news:        100% Groq
"""

import json
import os
import re
import time
import requests
from dataclasses import dataclass, field
from datetime import datetime, timezone
from dotenv import load_dotenv
from groq import Groq

load_dotenv()

groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))

# Gemini client — lazy init so missing key doesn't crash if not used
_gemini_client = None

def _get_gemini():
    global _gemini_client
    if _gemini_client is None:
        from google import genai
        _gemini_client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    return _gemini_client

GEMINI_MODEL = "gemini-2.5-flash-lite"
GROQ_MODEL   = "llama-3.3-70b-versatile"

BTC_CONTEXT_URL = "https://api.coingecko.com/api/v3/simple/price"
_BTC_CTX_TTL    = 30.0   # seconds between CoinGecko fetches (shared across all strategies)
_btc_ctx_cache: dict  = {}
_btc_ctx_ts:    float = 0.0

# ── Gemini rate limiter ───────────────────────────────────────────────────────
# Free tier: 20 req/day. Paid tier: much higher.
# GEMINI_MAX_PER_DAY: set in .env to increase (e.g. 200 for pay-as-you-go)
# GEMINI_MIN_INTERVAL_SEC: minimum seconds between any two Gemini calls globally
import threading as _threading
_GEMINI_MAX_PER_DAY    = int(os.getenv("GEMINI_MAX_PER_DAY", "18"))   # leave 2 for daily report
_GEMINI_MIN_INTERVAL   = int(os.getenv("GEMINI_MIN_INTERVAL_SEC", "300"))  # 5 min between calls
_gemini_calls_today: int = 0
_gemini_day_reset:  str  = ""   # date string YYYY-MM-DD of last reset
_gemini_last_call:  float = 0.0  # timestamp of last successful Gemini call
_gemini_rate_lock   = _threading.Lock()  # guards all 3 globals — 4 strategy threads share them

def _gemini_allowed() -> tuple[bool, str]:
    """Returns (allowed, reason). Reason is empty string when allowed."""
    global _gemini_calls_today, _gemini_day_reset, _gemini_last_call
    with _gemini_rate_lock:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != _gemini_day_reset:
            _gemini_calls_today = 0
            _gemini_day_reset   = today
        if _gemini_calls_today >= _GEMINI_MAX_PER_DAY:
            return False, f"daily limit reached ({_gemini_calls_today}/{_GEMINI_MAX_PER_DAY})"
        wait = _GEMINI_MIN_INTERVAL - (time.time() - _gemini_last_call)
        if wait > 0:
            return False, f"cooldown {wait:.0f}s ({_gemini_calls_today}/{_GEMINI_MAX_PER_DAY} today)"
        return True, ""

def _gemini_record_call():
    global _gemini_calls_today, _gemini_last_call
    with _gemini_rate_lock:
        _gemini_calls_today += 1
        _gemini_last_call    = time.time()

def gemini_quota_status() -> str:
    with _gemini_rate_lock:
        return f"{_gemini_calls_today}/{_GEMINI_MAX_PER_DAY} calls today | interval {_GEMINI_MIN_INTERVAL}s"

# ── Output types ──────────────────────────────────────────────────────────────

@dataclass
class EventAnalysis:
    """Gemini structured output for news/event impact."""
    event_detected: bool
    impact_level: str          # "CRITICO" | "ALTO" | "MEDIO" | "BAJO"
    estimated_probability: float
    reasoning: str


@dataclass
class Analysis:
    """Final blended analysis returned to strategies."""
    estimated_prob: float
    confidence: float
    direction: str             # "YES" | "NO" | "HOLD"
    edge: float                # estimated_prob - market_prob
    reasoning: str
    gemini_used: bool = False
    event_analysis: EventAnalysis | None = None


@dataclass
class LogicArbitrageResult:
    """Result from macro-correlation logic arbitrage analysis."""
    triggered: bool
    correlation_key: str
    correlation_desc: str
    logical_prob: float
    market_prob: float
    logic_gap: float
    news_age_sec: float
    reasoning: str
    direction: str
    confidence: float
    stale: bool = False


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fetch_btc_context() -> dict:
    global _btc_ctx_cache, _btc_ctx_ts
    now = time.time()
    if _btc_ctx_cache and now - _btc_ctx_ts < _BTC_CTX_TTL:
        return _btc_ctx_cache
    try:
        r = requests.get(
            BTC_CONTEXT_URL,
            params={"ids": "bitcoin", "vs_currencies": "usd",
                    "include_24hr_change": "true", "include_24hr_vol": "true"},
            timeout=5,
        )
        d = r.json().get("bitcoin", {})
        _btc_ctx_cache = {
            "price":     d.get("usd", 0),
            "change_24h": d.get("usd_24h_change", 0),
            "volume_24h": d.get("usd_24h_vol", 0),
        }
        _btc_ctx_ts = now
    except Exception:
        pass  # return stale cache on error
    return _btc_ctx_cache


def _extract_json(text: str) -> str:
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    start = text.find('{')
    end = text.rfind('}')
    if start != -1 and end != -1:
        return text[start:end+1]
    return re.sub(r"```json|```", "", text).strip()


# ── Gemini event analyzer ─────────────────────────────────────────────────────

def analyze_event(news_text: str, market_question: str) -> EventAnalysis | None:
    """
    Use Gemini Flash-Lite to analyze a news event and estimate impact on a market.
    Returns structured EventAnalysis or None on error.

    """
    if not os.getenv("GEMINI_API_KEY"):
        return None
    allowed, _ = _gemini_allowed()
    if not allowed:
        return None

    prompt = f"""You are a quantitative prediction market analyst specializing in event-driven trading.

MARKET QUESTION: {market_question}

NEWS/EVENT TEXT:
{news_text}

Analyze whether this news materially changes the probability of the market resolving YES.

First, write a concise step-by-step reasoning (Chain of Thought) explaining your logic based on the correlation rules.
Then, respond with valid JSON matching this exact schema (must be enclosed in a ```json block):
{{
  "event_detected": <boolean — true if news is relevant to this market>,
  "impact_level": <"CRITICO" | "ALTO" | "MEDIO" | "BAJO">,
  "estimated_probability": <float 0.0-1.0 — your estimate of YES probability after this news>,
  "reasoning": "<one concise sentence in English summarizing the logic>"
}}"""

    try:
        client = _get_gemini()
        from google.genai import types
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
                max_output_tokens=512,
            ),
        )
        raw = _extract_json(response.text or "")
        data = json.loads(raw)
        _gemini_record_call()

        analysis = EventAnalysis(
            event_detected=bool(data.get("event_detected", False)),
            impact_level=data.get("impact_level", "BAJO"),
            estimated_probability=float(data.get("estimated_probability", 0.5)),
            reasoning=data.get("reasoning", ""),
        )

        if analysis.event_detected and analysis.impact_level == "CRITICO":
            return _run_signal_review(client, news_text, market_question, analysis)

        return analysis

    except Exception as e:
        print(f"\n[GEMINI ERROR] {e}")
        return None


def _run_signal_review(client, news_text: str, market_question: str, bull_analysis: EventAnalysis) -> EventAnalysis:
    """Two-pass review of CRITICO signals: contrarian check then final arbitration."""
    print(f"\r{' '*120}\r\n[SIGNAL REVIEW] CRITICO detected — running contrarian check...")

    # Pass 1: Contrarian check
    bear_prompt = f"""You are a contrarian analyst. A previous analyst marked this news as CRITICO impact for the market with an estimated YES probability of {bull_analysis.estimated_probability:.2%}.
    
    MARKET QUESTION: {market_question}
    NEWS/EVENT: {news_text}
    BULL ANALYST REASONING: {bull_analysis.reasoning}
    
    Your job is to find flaws in this logic. Why might this news be a trap, irrelevant, already priced in, or actually bearish?
    Provide a step-by-step reasoning, then return valid JSON:
    {{
      "bear_reasoning": "<one concise sentence>",
      "estimated_probability": <float 0.0-1.0 - your bearish estimate>
    }}"""
    
    from google.genai import types
    allowed, reason = _gemini_allowed()
    if not allowed:
        print(f"[SIGNAL REVIEW] Gemini {reason} — skipping dual analysis")
        return bull_analysis
    try:
        bear_resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=bear_prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2, max_output_tokens=512)
        )
        bear_data = json.loads(_extract_json(bear_resp.text or ""))
        _gemini_record_call()
        bear_reason = bear_data.get("bear_reasoning", "No clear bear case.")
        bear_prob = float(bear_data.get("estimated_probability", 0.5))
    except Exception as e:
        print(f"[SIGNAL REVIEW] Contrarian check failed: {e}")
        return bull_analysis
        
    print(f"[SIGNAL REVIEW] Contrarian: Prob={bear_prob:.0%} | {bear_reason}")
    print(f"[SIGNAL REVIEW] Running final arbitration...")
    
    # Pass 2: Final arbitration
    judge_prompt = f"""You are the final risk arbitrator. You must decide the final probability and impact level.
    
    MARKET: {market_question}
    NEWS: {news_text}
    
    BULL ARGUMENT: Prob = {bull_analysis.estimated_probability:.2%} | Reasoning: {bull_analysis.reasoning}
    BEAR ARGUMENT: Prob = {bear_prob:.2%} | Reasoning: {bear_reason}
    
    Weigh both arguments. If the Bear exposes a critical flaw, downgrade the impact level to ALTO, MEDIO, or BAJO, and adjust the probability. If the Bull is undeniably correct, maintain CRITICO.
    
    First, provide a step-by-step reasoning. Then valid JSON:
    {{
      "impact_level": <"CRITICO" | "ALTO" | "MEDIO" | "BAJO">,
      "final_estimated_probability": <float 0.0-1.0>,
      "final_reasoning": "<one concise sentence>"
    }}"""
    
    allowed, reason = _gemini_allowed()
    if not allowed:
        # Bear agent ran but quota now exhausted — use average of bull + bear
        avg_prob = (bull_analysis.estimated_probability + bear_prob) / 2
        return EventAnalysis(
            event_detected=True,
            impact_level="ALTO",  # downgrade from CRITICO since no judge confirmation
            estimated_probability=avg_prob,
            reasoning=f"[PARTIAL] Bull/Bear avg. {bull_analysis.reasoning}",
        )
    try:
        judge_resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=judge_prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1, max_output_tokens=512)
        )
        judge_data = json.loads(_extract_json(judge_resp.text or ""))
        _gemini_record_call()

        final_impact = judge_data.get("impact_level", "ALTO")
        final_prob = float(judge_data.get("final_estimated_probability", 0.5))
        final_reason = judge_data.get("final_reasoning", "")

        print(f"[SIGNAL REVIEW] Arbitration: {final_impact} | Prob={final_prob:.0%} | {final_reason}")

        return EventAnalysis(
            event_detected=True,
            impact_level=final_impact,
            estimated_probability=final_prob,
            reasoning=f"[CONFIRMED] {final_reason}"
        )
    except Exception as e:
        print(f"[SIGNAL REVIEW] Arbitration failed: {e}")
        return bull_analysis


# ── Groq price/momentum analyzer ─────────────────────────────────────────────

def _analyze_with_groq(
    market_question: str,
    market_prob: float,
    btc_price: float,
    momentum_60s: float,
    btc_ctx: dict,
    asset_name: str = "BTC",
) -> dict:
    """
    Fast Groq analysis based on price data.
    """
    context_str = (
        f"BTC 24h change: {btc_ctx.get('change_24h', 0):.2f}%\n"
        f"BTC 24h volume: ${btc_ctx.get('volume_24h', 0):,.0f}"
        if btc_ctx else "BTC context unavailable."
    )

    prompt = f"""Quantitative prediction market analysis:

MARKET: {market_question}
POLYMARKET YES PRICE: {market_prob:.4f} ({market_prob:.2%})

REAL-TIME DATA:
{asset_name} spot price: ${btc_price:,.2f}
{asset_name} 60s momentum: {momentum_60s:+.4f} ({momentum_60s:+.3%})
{context_str}

Estimate the TRUE probability of YES resolving.
Respond ONLY with valid JSON (no markdown):
{{
  "estimated_prob": <float 0.0-1.0>,
  "confidence": <float 0.0-1.0>,
  "direction": "YES" or "NO" or "HOLD",
  "reasoning": "<one concise sentence>"
}}"""

    try:
        resp = groq_client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=150,
            temperature=0.05,
        )
        content = resp.choices[0].message.content or ""
        return json.loads(_extract_json(content))
    except Exception as e:
        return {
            "estimated_prob": market_prob,
            "confidence": 0.0,
            "direction": "HOLD",
            "reasoning": f"groq error: {e}",
        }


# ── Main entry point ──────────────────────────────────────────────────────────

def analyze(
    market_question: str,
    market_prob: float,
    btc_price: float,
    momentum_60s: float,
    news_text: str | None = None,
    extra_context: dict | None = None,
    asset_name: str = "BTC",
) -> Analysis:
    """
    Blend Groq (price) + Gemini (news) into final probability estimate.

    news_text: pass raw news headline/article text to activate Gemini.
    If no news_text, only Groq is used.

    Blend weights:
      No news:   Groq 100%
      News BAJO: Groq 70% + Gemini 30%
      News MEDIO: Groq 50% + Gemini 50%
      News ALTO:  Groq 30% + Gemini 70%
      News CRITICO: Groq 10% + Gemini 90%

    """
    btc_ctx = _fetch_btc_context()

    # Groq analysis (always runs)
    groq_result = _analyze_with_groq(
        market_question, market_prob, btc_price, momentum_60s, btc_ctx, asset_name
    )
    groq_prob = float(groq_result.get("estimated_prob", market_prob))
    groq_confidence = float(groq_result.get("confidence", 0.5))
    groq_reasoning = groq_result.get("reasoning", "")

    # Gemini analysis (only if news provided and API key set)
    event = None
    gemini_used = False
    final_prob = groq_prob
    final_confidence = groq_confidence

    if news_text and os.getenv("GEMINI_API_KEY"):
        event = analyze_event(news_text, market_question)
        if event and event.event_detected:
            gemini_used = True
            weights = {
                "BAJO":    (0.70, 0.30),
                "MEDIO":   (0.50, 0.50),
                "ALTO":    (0.30, 0.70),
                "CRITICO": (0.10, 0.90),
            }
            w_groq, w_gemini = weights.get(event.impact_level, (0.50, 0.50))
            final_prob = w_groq * groq_prob + w_gemini * event.estimated_probability
            # Boost confidence when Gemini detects high-impact event
            impact_boost = {"BAJO": 0.0, "MEDIO": 0.05, "ALTO": 0.10, "CRITICO": 0.20}
            final_confidence = min(0.95, groq_confidence + impact_boost.get(event.impact_level, 0))

    edge = final_prob - market_prob
    if abs(edge) < 0.02:
        direction = "HOLD"
    elif edge > 0:
        direction = "YES"
    else:
        direction = "NO"

    reasoning = groq_reasoning
    if event and event.event_detected:
        reasoning = f"[{event.impact_level}] {event.reasoning} | Price: {groq_reasoning}"

    return Analysis(
        estimated_prob=round(final_prob, 4),
        confidence=round(final_confidence, 4),
        direction=direction,
        edge=round(edge, 4),
        reasoning=reasoning,
        gemini_used=gemini_used,
        event_analysis=event,
    )


# ── Logic Arbitrage ───────────────────────────────────────────────────────────

MAX_NEWS_AGE_SEC    = 900   # 15 min — RSS breaking news appears within 1-5 min of publication;
                            # articles older than 15 min are likely already priced in
LOGIC_GAP_THRESHOLD = 0.10  # 10% minimum gap to trigger a logic arb trade

# Macro-correlation map for BTC/crypto markets.
# Each entry: keywords to detect the event, directional bias on BTC Up/Down markets.
CORRELATIONS: list[dict] = [
    {
        "key":      "DXY_DOWN",
        "keywords": ["dxy down", "dollar index falls", "dollar weakens", "weak dollar",
                     "dollar decline", "dxy drops", "dollar selloff"],
        "desc":     "DXY down -> BTC up (inverse dollar correlation)",
        "bias":     +0.08,
        "target":   "btc",
    },
    {
        "key":      "DXY_UP",
        "keywords": ["dxy up", "dollar strengthens", "strong dollar", "dollar surge",
                     "dxy rises", "dollar gains", "dollar rallies"],
        "desc":     "DXY up -> BTC down (inverse dollar correlation)",
        "bias":     -0.08,
        "target":   "btc",
    },
    {
        "key":      "FED_RATE_CUT",
        "keywords": ["rate cut", "fed cut", "dovish fed", "rate cuts", "lower rates",
                     "quantitative easing", "fed pivot", "fed eases", "powell dovish"],
        "desc":     "Fed rate cut / dovish pivot -> BTC positive (risk-on liquidity)",
        "bias":     +0.12,
        "target":   "btc",
    },
    {
        "key":      "FED_RATE_HIKE",
        "keywords": ["rate hike", "fed hike", "hawkish fed", "higher rates",
                     "quantitative tightening", "fed tightens", "powell hawkish"],
        "desc":     "Fed rate hike / hawkish stance -> BTC negative (liquidity drain)",
        "bias":     -0.10,
        "target":   "btc",
    },
    {
        "key":      "ETF_APPROVAL",
        "keywords": ["etf approved", "etf approval", "bitcoin etf approved",
                     "spot etf approved", "sec approves etf", "bitcoin spot etf"],
        "desc":     "Bitcoin spot ETF approval -> BTC strongly positive (institutional inflows)",
        "bias":     +0.15,
        "target":   "btc",
    },
    {
        "key":      "ETF_REJECTION",
        "keywords": ["etf rejected", "etf denial", "sec rejects etf",
                     "bitcoin etf rejected", "spot etf denied"],
        "desc":     "Bitcoin spot ETF rejection -> BTC strongly negative",
        "bias":     -0.15,
        "target":   "btc",
    },
    {
        "key":      "REGULATORY_NEGATIVE",
        "keywords": ["sec lawsuit", "sec charges", "crypto ban", "ban bitcoin",
                     "crackdown on crypto", "arrested for bitcoin", "bitcoin seized"],
        "desc":     "Regulatory negative action -> BTC down (legal/compliance risk)",
        "bias":     -0.12,
        "target":   "btc",
    },
    {
        "key":      "REGULATORY_POSITIVE",
        "keywords": ["legal tender", "strategic reserve", "crypto friendly",
                     "regulation clarity", "bitcoin reserve", "pro-crypto"],
        "desc":     "Positive regulatory development -> BTC up (legitimization)",
        "bias":     +0.10,
        "target":   "btc",
    },
    {
        "key":      "INFLATION_HEDGE",
        "keywords": ["cpi higher", "inflation surge", "inflation beats", "hot cpi",
                     "inflation rises", "inflation jumps", "cpi above"],
        "desc":     "High inflation reading -> BTC slight positive (digital gold hedge)",
        "bias":     +0.05,
        "target":   "btc",
    },
    {
        "key":      "RISK_OFF",
        "keywords": ["recession fears", "gdp contraction", "market crash",
                     "stock market crash", "risk-off", "equity selloff", "bear market"],
        "desc":     "Risk-off macro event -> BTC down (equity correlation in stress)",
        "bias":     -0.08,
        "target":   "btc",
    },
    {
        "key":      "EXCHANGE_HACK",
        "keywords": ["exchange hacked", "exchange hack", "binance hack", "coinbase hack",
                     "funds stolen", "crypto stolen", "hot wallet drained"],
        "desc":     "Major exchange hack -> BTC down (contagion/confidence risk)",
        "bias":     -0.10,
        "target":   "btc",
    },
    {
        "key":      "WHALE_ACCUMULATION",
        "keywords": ["whale buys", "whale accumulation", "large btc purchase",
                     "institutions buying", "microstrategy buys", "blackrock buys"],
        "desc":     "Institutional BTC accumulation -> BTC positive (named actor required)",
        "bias":     +0.07,
        "target":   "btc",
    },
    # ── XRP / Ripple specific ─────────────────────────────────────────────────
    {
        "key":      "XRP_SEC_WIN",
        "keywords": ["sec loses", "ripple wins", "xrp not security",
                     "ripple lawsuit dismissed", "court rules xrp", "xrp victory",
                     "ripple victory", "xrp legal win", "sec case dismissed"],
        "desc":     "Ripple wins SEC case -> XRP strongly positive (legal clarity unlocks institutional buying)",
        "bias":     +0.20,
        "target":   "xrp",
    },
    {
        "key":      "XRP_SEC_LOSE",
        "keywords": ["sec wins", "ripple loses", "xrp is security",
                     "ripple fined", "court rules against ripple", "ripple appeal denied",
                     "xrp delisted", "ripple settlement rejected"],
        "desc":     "Ripple loses SEC case -> XRP strongly negative (regulatory overhang confirmed)",
        "bias":     -0.20,
        "target":   "xrp",
    },
    {
        "key":      "XRP_ADOPTION",
        "keywords": ["ripple partnership", "ripple payment", "xrp payment",
                     "bank adopts xrp", "ripple cbdc", "ripple on demand",
                     "xrp ledger", "swift alternative ripple", "central bank ripple"],
        "desc":     "Ripple/XRP adoption by financial institutions -> XRP positive",
        "bias":     +0.12,
        "target":   "xrp",
    },
    {
        "key":      "XRP_LISTING",
        "keywords": ["xrp listed", "xrp relisted", "coinbase lists xrp",
                     "xrp etf", "xrp spot etf", "exchange re-lists xrp"],
        "desc":     "XRP exchange listing or ETF approval -> XRP positive",
        "bias":     +0.10,
        "target":   "xrp",
    },
    {
        "key":      "XRP_RIPPLE_NEGATIVE",
        "keywords": ["ripple hack", "xrp hack", "ripple scandal", "ripple ceo arrested",
                     "ripple banned", "xrp banned", "ripple shutdown"],
        "desc":     "Ripple/XRP negative corporate event -> XRP negative",
        "bias":     -0.12,
        "target":   "xrp",
    },
]

# Macro correlation keys that apply to ALL crypto assets (not just BTC)
_MACRO_KEYS = frozenset({
    "FED_RATE_CUT", "FED_RATE_HIKE", "RISK_OFF", "INFLATION_HEDGE",
    "REGULATORY_POSITIVE", "REGULATORY_NEGATIVE", "ETF_APPROVAL", "ETF_REJECTION",
})


def _match_correlation(news_text: str, target: str = "btc") -> dict | None:
    t = news_text.lower()
    # Target-specific match first (e.g. XRP_SEC_WIN for xrp)
    for c in CORRELATIONS:
        if c.get("target", "btc") == target:
            if any(k in t for k in c["keywords"]):
                return c
    # Fall back to macro correlations that affect all crypto (Fed, ETF, regulatory)
    if target != "btc":
        for c in CORRELATIONS:
            if c.get("target") == "btc" and c["key"] in _MACRO_KEYS:
                if any(k in t for k in c["keywords"]):
                    return c
    return None


def _discover_correlation(news_text: str, target: str) -> dict | None:
    """
    Ask Gemini to detect any directional effect on the asset not in the hardcoded map.
    Called only when _match_correlation returns None (new/unknown event types).
    Returns a correlation dict compatible with CORRELATIONS entries, or None.
    """
    allowed, _ = _gemini_allowed()
    if not allowed:
        return None

    asset = target.upper()
    prompt = f"""You are a quantitative macro-crypto correlation analyst.

NEWS HEADLINE:
{news_text}

TARGET ASSET: {asset}

Does this news have a clear directional effect on {asset} price in the next 1-4 hours?

Consider: regulatory news, exchange events, ETF flows, whale moves, macro (DXY, rates, risk-on/off), geopolitics.

Respond with valid JSON in a ```json block:
{{
  "has_correlation": <boolean — true only if clear directional effect exists>,
  "direction": <"bullish" | "bearish" | "neutral">,
  "magnitude": <float 0.03-0.12 — estimated probability shift>,
  "key": "<SHORT_CAPS_KEY e.g. ETF_INFLOW or EXCHANGE_HACK>",
  "desc": "<one sentence: event → expected price effect on {asset}>",
  "confidence": <float 0.0-1.0>,
  "reasoning": "<one sentence explaining the logic>"
}}

Only set has_correlation=true if confidence > 0.65. Routine news, already-priced events → false."""

    try:
        client = _get_gemini()
        from google.genai import types
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
                max_output_tokens=256,
            ),
        )
        data = json.loads(_extract_json(response.text or ""))
        _gemini_record_call()

        if not data.get("has_correlation"):
            return None
        confidence = float(data.get("confidence", 0.0))
        if confidence < 0.65:
            return None
        direction = data.get("direction", "neutral")
        if direction == "neutral":
            return None

        magnitude = max(0.03, min(0.12, float(data.get("magnitude", 0.05))))
        bias = magnitude if direction == "bullish" else -magnitude

        return {
            "key":        data.get("key", "DYNAMIC"),
            "keywords":   [],
            "desc":       data.get("desc", ""),
            "bias":       bias,
            "target":     target,
            "_dynamic":   True,
            "_confidence": confidence,
            "_reasoning": data.get("reasoning", ""),
        }
    except Exception as e:
        print(f"\n[DYNAMIC CORRELATION ERROR] {e}")
        return None


def analyze_logic_arbitrage(
    news_text: str,
    news_timestamp: datetime,
    market_question: str,
    market_prob: float,
    target: str = "btc",
    whale_sentiment: str = "NEUTRAL",
) -> "LogicArbitrageResult | None":
    """
    Detects macro-correlation gaps between news events and Polymarket prices.

    Flow:
      1. Check news age (stale if > MAX_NEWS_AGE_SEC)
      2. Match correlation keywords → directional prior
      3. Ask Gemini to estimate logical probability given the correlation
      4. If |logical_prob - market_prob| >= LOGIC_GAP_THRESHOLD → triggered

    Returns None if Gemini unavailable or no correlation matched.
    """
    if not os.getenv("GEMINI_API_KEY"):
        return None
    allowed, reason = _gemini_allowed()
    if not allowed:
        print(f"\r{' '*120}\r\n[LOGIC ARBITRAGE] Gemini {reason} — skipping")
        return None

    # Age check — gaps older than MAX_NEWS_AGE_SEC are likely already arbed away
    now = datetime.now(timezone.utc)
    if news_timestamp.tzinfo is None:
        news_timestamp = news_timestamp.replace(tzinfo=timezone.utc)
    news_age_sec = (now - news_timestamp).total_seconds()

    if news_age_sec > MAX_NEWS_AGE_SEC:
        print(f"\r{' '*120}\r\n[LOGIC ARBITRAGE] STALE — article published {news_age_sec/60:.1f}min ago (max {MAX_NEWS_AGE_SEC//60}min) — skip")
        return LogicArbitrageResult(
            triggered=False, stale=True,
            correlation_key="STALE", correlation_desc="news too old",
            logical_prob=market_prob, market_prob=market_prob, logic_gap=0.0,
            news_age_sec=news_age_sec, reasoning="news stale", direction="HOLD", confidence=0.0,
        )

    correlation = _match_correlation(news_text, target=target)
    if correlation is None:
        # Hardcoded map missed — ask Gemini to discover correlation dynamically
        correlation = _discover_correlation(news_text, target)
        if correlation is None:
            return None
        print(f"\r{' '*120}\r\n[DYNAMIC CORR] {correlation['key']} | "
              f"bias {correlation['bias']:+.0%} | conf {correlation['_confidence']:.0%} | "
              f"{correlation['desc']}")

    biased_prior = max(0.05, min(0.95, market_prob + correlation["bias"]))

    prompt = f"""You are a quantitative macro-crypto correlation analyst specializing in Polymarket prediction markets.

KNOWN MACRO CORRELATION:
{correlation["desc"]}
Directional bias on {target.upper()}: {correlation["bias"]:+.0%}

NEWS HEADLINE (age: {news_age_sec:.0f}s):
{news_text}

MARKET QUESTION: {market_question}
CURRENT POLYMARKET YES PRICE: {market_prob:.2%}
CORRELATION-ADJUSTED PRIOR: {biased_prior:.2%}

Task: Estimate the true probability of YES given this macro correlation and news.
- First, provide a brief step-by-step reasoning (Chain of Thought) analyzing the correlation.
- If the news CONFIRMS the correlation pattern, weight heavily toward the adjusted prior.
- If the news is AMBIGUOUS or WEAKLY related, stay closer to the market price.
- If the correlation does NOT apply to this specific market question, set correlation_confirmed=false.

Then, respond with valid JSON matching this exact schema (must be enclosed in a ```json block):
{{
  "relevance_score": <int 1-10 — how actionable is this news RIGHT NOW? 10=breaking/critical, 1=routine/already-priced>,
  "logical_prob": <float 0.0-1.0>,
  "confidence": <float 0.0-1.0>,
  "correlation_confirmed": <boolean — true only if news clearly triggers this correlation>,
  "reasoning": "<one concise English sentence explaining the logic>"
}}"""

    try:
        client = _get_gemini()
        from google.genai import types
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
                max_output_tokens=512,
            ),
        )
        data = json.loads(_extract_json(response.text or ""))
        _gemini_record_call()

        # Opt 2: relevance pre-filter — skip low-value news (routine, already priced-in)
        relevance = int(data.get("relevance_score", 5))
        if relevance < 7:
            print(f"\r{' '*120}\r\n[LOGIC ARBITRAGE] Low relevance ({relevance}/10) — skipping trade")
            return LogicArbitrageResult(
                triggered=False, stale=False,
                correlation_key=correlation["key"], correlation_desc=correlation["desc"],
                logical_prob=market_prob, market_prob=market_prob, logic_gap=0.0,
                news_age_sec=news_age_sec, reasoning=f"low relevance {relevance}/10",
                direction="HOLD", confidence=0.0,
            )

        logical_prob  = max(0.0, min(1.0, float(data.get("logical_prob", market_prob))))
        confidence    = max(0.0, min(1.0, float(data.get("confidence", 0.5))))
        confirmed     = bool(data.get("correlation_confirmed", False))
        reasoning     = data.get("reasoning", "")

        logic_gap = logical_prob - market_prob
        
        # Exponential News Decay (Half-Life)
        HALF_LIFE_SEC = 300.0  # 5 minutos
        decay_factor = 0.5 ** (news_age_sec / HALF_LIFE_SEC)
        
        decayed_logic_gap = logic_gap * decay_factor
        decayed_logical_prob = market_prob + decayed_logic_gap

        if abs(decayed_logic_gap) < 0.02:
            direction = "HOLD"
        elif decayed_logic_gap > 0:
            direction = "YES"
        else:
            direction = "NO"

        triggered = confirmed and abs(decayed_logic_gap) >= LOGIC_GAP_THRESHOLD

        # WHALE CONFLUENCE VETO — symmetric: block YES on BEARISH whales, NO on BULLISH whales
        if direction == "YES" and whale_sentiment == "BEARISH":
            triggered = False
            reasoning = f"[WHALE VETO] Massive exchange inflow detected. Potential sell-trap. {reasoning}"
        elif direction == "NO" and whale_sentiment == "BULLISH":
            triggered = False
            reasoning = f"[WHALE VETO] Strong whale accumulation detected. Potential pump. {reasoning}"

        return LogicArbitrageResult(
            triggered=triggered,
            correlation_key=correlation["key"],
            correlation_desc=f"{correlation['desc']} [Decay: {decay_factor:.2f}x]",
            logical_prob=round(decayed_logical_prob, 4),
            market_prob=market_prob,
            logic_gap=round(decayed_logic_gap, 4),
            news_age_sec=round(news_age_sec, 1),
            reasoning=f"[Age: {news_age_sec:.0f}s] {reasoning}",
            direction=direction,
            confidence=round(confidence, 4),
            stale=False,
        )

    except Exception as e:
        print(f"\n[LOGIC ARBITRAGE ERROR] {e}")
        return None

# ── Audit Log ─────────────────────────────────────────────────────────────────

import threading as _threading
_audit_lock = _threading.Lock()

def save_audit_log(tag: str, market: str, gap: float, prob: float, action: str, reason: str, ai_bias: str, impact: str):
    """
    Stores up to 100 signal evaluations (circular buffer) where gap > 4%,
    regardless of whether they resulted in a trade or were blocked/discarded.
    """
    # Usamos logs/audit.json
    log_file = os.path.join("logs", "audit.json")
    with _audit_lock:
        try:
            if os.path.exists(log_file):
                with open(log_file, "r", encoding="utf-8") as f:
                    logs = json.load(f)
            else:
                logs = []
        except Exception:
            logs = []

        logs.append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "tag": tag,
            "market": market,
            "gap": gap,
            "prob": prob,
            "action": action,
            "reason": reason,
            "ai_bias": ai_bias,
            "impact": impact
        })

        # Circular buffer — keep last 100 entries
        logs = logs[-100:]
        try:
            os.makedirs("logs", exist_ok=True)
            tmp = log_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(logs, f)
            os.replace(tmp, log_file)
        except Exception:
            pass

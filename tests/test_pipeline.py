"""
Pipeline test -- verifies each component works before running the full bot.
Run from project root:
    venv\\Scripts\\python tests/test_pipeline.py
"""

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from dotenv import load_dotenv
load_dotenv()

PASS = "  [PASS]"
FAIL = "  [FAIL]"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = ""):
    marker = PASS if ok else FAIL
    print(f"{marker}  {name}" + (f" — {detail}" if detail else ""))
    results.append((name, ok, detail))


def section(title: str):
    print(f"\n{'-'*60}")
    print(f"  {title}")
    print(f"{'-'*60}")


# ── 1. Unit: Kelly criterion ──────────────────────────────────────────────────

section("1. Kelly criterion (no API)")

from kelly import kelly, MAX_GLOBAL_PCT

k = kelly(estimated_prob=0.70, market_prob=0.50, bankroll=1000.0, confidence=0.80)
check("positive EV trade", k.is_positive_ev,
      f"bet=${k.bet_amount:.2f} f={k.fraction:.2%} EV={k.expected_value:+.4f}")

k_edge = kelly(estimated_prob=0.52, market_prob=0.50, bankroll=1000.0, confidence=0.80)
check("edge too small → no trade", not k_edge.is_positive_ev,
      f"reason: {k_edge.capped_reason}")

k_conf = kelly(estimated_prob=0.70, market_prob=0.50, bankroll=1000.0, confidence=0.40)
check("confidence too low → no trade", not k_conf.is_positive_ev,
      f"reason: {k_conf.capped_reason}")

k_cap = kelly(estimated_prob=0.70, market_prob=0.50, bankroll=1000.0, confidence=0.80,
              already_committed_usdc=200.0)
check("global cap exhausted → no trade", not k_cap.is_positive_ev,
      f"reason: {k_cap.capped_reason}")

k_bajo = kelly(estimated_prob=0.70, market_prob=0.50, bankroll=1000.0, confidence=0.80,
               already_committed_usdc=100.0, impact_level="BAJO")
k_critico = kelly(estimated_prob=0.70, market_prob=0.50, bankroll=1000.0, confidence=0.80,
                  already_committed_usdc=100.0, impact_level="CRITICO")
check("CRITICO gets more capital than BAJO",
      k_critico.bet_amount > k_bajo.bet_amount,
      f"CRITICO=${k_critico.bet_amount:.2f}  BAJO=${k_bajo.bet_amount:.2f}")


# ── 2. Unit: Gap and confluence ───────────────────────────────────────────────

section("2. Gap detection + signal confluence (no API)")

from strategies.crypto_strategy import _momentum_to_prob, calculate_final_score, THRESHOLD
from analyzer import Analysis, EventAnalysis

implied_btc_1pct = _momentum_to_prob(0.01, 20.0)
check("+1% BTC momentum → 70% implied prob",
      abs(implied_btc_1pct - 0.70) < 0.001, f"got {implied_btc_1pct:.2%}")

implied_xrp_1pct = _momentum_to_prob(0.01, 30.0)
check("+1% XRP momentum → 80% implied prob",
      abs(implied_xrp_1pct - 0.80) < 0.001, f"got {implied_xrp_1pct:.2%}")

check("clamp at 0.95 max", _momentum_to_prob(0.10, 20.0) == 0.95, "")
check("clamp at 0.05 min", _momentum_to_prob(-0.10, 20.0) == 0.05, "")

event_alto = EventAnalysis(event_detected=True, impact_level="ALTO",
                           estimated_probability=0.68, reasoning="bullish news")
analysis_bull = Analysis(estimated_prob=0.68, confidence=0.80,
                         direction="YES", edge=0.18, reasoning="test",
                         gemini_used=True, event_analysis=event_alto)
r1 = calculate_final_score(gap=0.10, analysis=analysis_bull, poly_prob=0.50)
check("gap YES + AI YES ALTO → BUY_REINFORCED",
      r1.action == "BUY_REINFORCED", f"got: {r1.action}")

event_bear = EventAnalysis(event_detected=True, impact_level="ALTO",
                           estimated_probability=0.35, reasoning="bearish news")
analysis_bear = Analysis(estimated_prob=0.35, confidence=0.80,
                         direction="NO", edge=-0.15, reasoning="test",
                         gemini_used=True, event_analysis=event_bear)
r2 = calculate_final_score(gap=0.10, analysis=analysis_bear, poly_prob=0.50)
check("gap YES + AI NO ALTO → BLOCKED", r2.action == "BLOCKED", f"got: {r2.action}")

analysis_neutral = Analysis(estimated_prob=0.54, confidence=0.60,
                            direction="YES", edge=0.04, reasoning="test",
                            gemini_used=False, event_analysis=None)
r3 = calculate_final_score(gap=0.10, analysis=analysis_neutral, poly_prob=0.50)
check("gap YES + no AI conviction → BUY",
      r3.action in ("BUY", "BUY_REINFORCED"), f"got: {r3.action}")

r4 = calculate_final_score(gap=0.02, analysis=analysis_neutral, poly_prob=0.50)
check(f"gap 2% below {THRESHOLD:.0%} threshold → HOLD",
      r4.action == "HOLD", f"got: {r4.action}")

event_crit = EventAnalysis(event_detected=True, impact_level="CRITICO",
                           estimated_probability=0.75, reasoning="etf approved")
analysis_crit = Analysis(estimated_prob=0.75, confidence=0.90,
                         direction="YES", edge=0.25, reasoning="test",
                         gemini_used=True, event_analysis=event_crit)
r5 = calculate_final_score(gap=0.03, analysis=analysis_crit, poly_prob=0.50)
check("CRITICO + small gap → BUY_CRITICO",
      r5.action == "BUY_CRITICO", f"got: {r5.action}")


# ── 3. Unit: Correlation matching ─────────────────────────────────────────────

section("3. Correlation map (no API)")

from analyzer import _match_correlation

c1 = _match_correlation("Fed cuts rates 50bps dovish pivot today", target="btc")
check("FED_RATE_CUT matches BTC",
      c1 is not None and c1["key"] == "FED_RATE_CUT",
      f"got: {c1['key'] if c1 else None}")

c2 = _match_correlation("Ripple wins SEC case xrp not security", target="xrp")
check("XRP_SEC_WIN matches XRP",
      c2 is not None and c2["key"] == "XRP_SEC_WIN",
      f"got: {c2['key'] if c2 else None}")

c3 = _match_correlation("Bitcoin ETF approved by SEC today", target="xrp")
check("ETF_APPROVAL macro fallback applies to XRP",
      c3 is not None and c3["key"] == "ETF_APPROVAL",
      f"got: {c3['key'] if c3 else None}")

c4 = _match_correlation("Local sports team wins championship", target="btc")
check("irrelevant news → no match", c4 is None, "")

c5 = _match_correlation("whale buys consolidation possible whale accumulation", target="btc")
check("WHALE_ACCUMULATION matches BTC",
      c5 is not None and c5["key"] == "WHALE_ACCUMULATION",
      f"got: {c5['key'] if c5 else None}")


# ── 4. Connection: Binance WebSocket ─────────────────────────────────────────

section("4. Binance WebSocket — live BTC price")

async def test_binance():
    import websockets as ws
    uri = "wss://stream.binance.com:9443/ws/btcusdt@trade"
    try:
        t0 = time.time()
        async with ws.connect(uri, ping_interval=None, open_timeout=8) as conn:
            prices = []
            for _ in range(3):
                raw = await asyncio.wait_for(conn.recv(), timeout=5.0)
                data = json.loads(raw)
                prices.append(float(data["p"]))
            elapsed = (time.time() - t0) * 1000
            check("Binance WebSocket — BTC ticks", True,
                  f"{len(prices)} ticks | last=${prices[-1]:,.2f} | {elapsed:.0f}ms")
    except Exception as e:
        check("Binance WebSocket — BTC ticks", False, str(e))

asyncio.run(test_binance())


# ── 5. Connection: Polymarket Gamma API ──────────────────────────────────────

section("5. Polymarket Gamma API — market discovery")

from strategies.crypto_strategy import find_all_crypto_markets

for asset, keywords in [("BTC", ["bitcoin", "btc"]), ("ETH", ["ethereum", "eth"]),
                         ("SOL", ["solana", "sol"]), ("XRP", ["xrp", "ripple"])]:
    try:
        t0 = time.time()
        markets = find_all_crypto_markets(keywords)
        elapsed = (time.time() - t0) * 1000
        if markets:
            market, mtype = markets[0]
            q = market.get("question", "")[:50]
            check(f"Polymarket {asset} market", True,
                  f'"{q}" | {mtype} | {elapsed:.0f}ms')
        else:
            check(f"Polymarket {asset} market", False, "no active market found")
    except Exception as e:
        check(f"Polymarket {asset} market", False, str(e))


# ── 6. API: Groq ──────────────────────────────────────────────────────────────

section("6. Groq API — fast price analysis (~200ms)")

from analyzer import _analyze_with_groq

try:
    t0 = time.time()
    result = _analyze_with_groq(
        market_question="Will Bitcoin be above $100k by 3PM ET today?",
        market_prob=0.52,
        btc_price=98500.0,
        momentum_60s=0.008,
        btc_ctx={"change_24h": 1.2, "volume_24h": 32e9},
    )
    elapsed = (time.time() - t0) * 1000
    valid = "estimated_prob" in result and 0 <= result.get("estimated_prob", -1) <= 1
    check("Groq API response", valid,
          f"prob={result.get('estimated_prob', '?'):.2%} "
          f"dir={result.get('direction','?')} {elapsed:.0f}ms")
except Exception as e:
    check("Groq API response", False, str(e))


# ── 7. API: Gemini ────────────────────────────────────────────────────────────

section("7. Gemini API — news event analysis (~800ms)")

from analyzer import analyze_event

if os.getenv("GEMINI_API_KEY"):
    try:
        t0 = time.time()
        ev = analyze_event(
            news_text="Federal Reserve cuts interest rates by 50bps, signaling dovish pivot.",
            market_question="Will Bitcoin be above $100k by end of day?",
        )
        elapsed = (time.time() - t0) * 1000
        if ev:
            valid_impact = ev.impact_level in ("CRITICO", "ALTO", "MEDIO", "BAJO")
            valid_prob   = 0.0 <= ev.estimated_probability <= 1.0
            check("Gemini API response schema", valid_impact and valid_prob,
                  f"impact={ev.impact_level} prob={ev.estimated_probability:.2%} {elapsed:.0f}ms")
            check("Gemini detected event as relevant", ev.event_detected,
                  f"reasoning: {ev.reasoning[:60]}")
        else:
            check("Gemini API response schema", False, "returned None")
    except Exception as e:
        check("Gemini API response schema", False, str(e))
else:
    check("Gemini API", False, "GEMINI_API_KEY not set — skip")


# ── 8. Logic arbitrage end-to-end ─────────────────────────────────────────────

section("8. Logic arbitrage — full correlation + Gemini path")

from analyzer import analyze_logic_arbitrage

if os.getenv("GEMINI_API_KEY"):
    try:
        t0 = time.time()
        news_ts = datetime.now(timezone.utc)
        la = analyze_logic_arbitrage(
            news_text="Fed cuts rates 50bps — dovish pivot signals end of tightening cycle.",
            news_timestamp=news_ts,
            market_question="Will Bitcoin go UP or DOWN today by 3PM ET?",
            market_prob=0.50,
            target="btc",
        )
        elapsed = (time.time() - t0) * 1000
        if la:
            check("Logic arb FED_RATE_CUT → triggered",
                  la.triggered and la.correlation_key == "FED_RATE_CUT",
                  f"key={la.correlation_key} gap={la.logic_gap:+.2%} "
                  f"conf={la.confidence:.0%} {elapsed:.0f}ms")
        else:
            check("Logic arb FED_RATE_CUT", False, "returned None")
    except Exception as e:
        check("Logic arb FED_RATE_CUT", False, str(e))

    # Stale news check
    try:
        old_ts = datetime(2024, 1, 1, tzinfo=timezone.utc)
        la_stale = analyze_logic_arbitrage(
            news_text="Fed cuts rates 50bps dovish",
            news_timestamp=old_ts,
            market_question="Will Bitcoin go UP today?",
            market_prob=0.50,
            target="btc",
        )
        check("Stale news → not triggered",
              la_stale is not None and la_stale.stale and not la_stale.triggered,
              f"stale={la_stale.stale if la_stale else '?'}")
    except Exception as e:
        check("Stale news check", False, str(e))
else:
    check("Logic arbitrage", False, "GEMINI_API_KEY not set — skip")


# ── 9. News sources ───────────────────────────────────────────────────────────

section("9. News sources — individual fetchers")

from news_monitor import (_fetch_rss, _fetch_finnhub,
                          _fetch_blockchain_info_whales, _fetch_newsapi)

for name, url in [
    ("CoinTelegraph RSS", "https://cointelegraph.com/rss"),
    ("CoinDesk RSS",      "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Decrypt RSS",       "https://decrypt.co/feed"),
]:
    t0 = time.time()
    headlines = _fetch_rss(name.replace(" RSS", ""), url)
    elapsed = (time.time() - t0) * 1000
    check(name, len(headlines) > 0,
          f"{len(headlines)} headlines | {elapsed:.0f}ms" +
          (f' | latest: "{headlines[0]["title"][:50]}"' if headlines else ""))

if os.getenv("FINNHUB_API_KEY"):
    t0 = time.time()
    fh = _fetch_finnhub()
    elapsed = (time.time() - t0) * 1000
    check("Finnhub API", len(fh) > 0,
          f"{len(fh)} headlines | {elapsed:.0f}ms")
else:
    check("Finnhub API", False, "FINNHUB_API_KEY not set")

t0 = time.time()
bc = _fetch_blockchain_info_whales()
elapsed = (time.time() - t0) * 1000
check("blockchain.info whale mempool", True,
      f"{len(bc)} whale txs (≥10 BTC) | {elapsed:.0f}ms")

if os.getenv("NEWSAPI_KEY"):
    t0 = time.time()
    na = _fetch_newsapi()
    elapsed = (time.time() - t0) * 1000
    check("NewsAPI", len(na) > 0, f"{len(na)} headlines | {elapsed:.0f}ms")
else:
    check("NewsAPI", False, "NEWSAPI_KEY not set")


# ── 10. Executor: paper trade ─────────────────────────────────────────────────

section("10. Executor — paper trade + log write")

from executor import execute, TradeOrder

order = TradeOrder(
    market_question="Will Bitcoin go UP today? [TEST]",
    condition_id="test-condition-id",
    token_id="test-token-id",
    side="YES",
    amount_usdc=25.00,
    market_prob=0.50,
    estimated_prob=0.68,
    kelly_fraction=0.05,
    mode="PAPER",
)

try:
    result = execute(order)
    check("Paper trade executed", result.success, result.message[:70])
    log_exists = os.path.exists("logs/trades.jsonl")
    check("Trade written to logs/trades.jsonl", log_exists)
    if log_exists:
        with open("logs/trades.jsonl", encoding="utf-8") as f:
            last_line = f.readlines()[-1]
        td = json.loads(last_line)
        correct = td["order"]["side"] == "YES" and td["order"]["amount_usdc"] == 25.0
        check("Log entry fields correct", correct,
              f'side={td["order"]["side"]} amount=${td["order"]["amount_usdc"]}')
except Exception as e:
    check("Paper trade executed", False, str(e))


# ── Summary ───────────────────────────────────────────────────────────────────

section("SUMMARY")

passed = sum(1 for _, ok, _ in results if ok)
failed = sum(1 for _, ok, _ in results if not ok)
total  = len(results)

print(f"\n  {passed}/{total} passed  |  {failed} failed\n")

if failed:
    print("  Failed checks:")
    for name, ok, detail in results:
        if not ok:
            print(f"    x  {name}" + (f" — {detail}" if detail else ""))
    print()

sys.exit(0 if failed == 0 else 1)

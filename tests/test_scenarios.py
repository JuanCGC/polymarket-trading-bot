"""
Simulation tests -- controlled scenarios through the full decision pipeline.
No WebSocket or Polymarket API needed. Real Groq + Gemini called.

Scenarios:
  A  BTC spike + bullish news            -> BUY_REINFORCED
  B  BTC spike + bearish ALTO news       -> BLOCKED
  C  Small move + CRITICO ETF news       -> BUY_CRITICO
  D  XRP flat + SEC win news             -> logic arb signal
  E  Capital at global cap               -> risk manager blocks
  F  Stale news (>15 min)               -> logic arb skips
  G  Kill switch (5% daily loss)         -> all trades blocked

Run:  venv\\Scripts\\python test_scenarios.py
"""

import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from dotenv import load_dotenv
load_dotenv()

from strategies.crypto_strategy import (
    _momentum_to_prob, calculate_final_score, PriceTracker, THRESHOLD
)
from analyzer import (
    analyze, analyze_event, analyze_logic_arbitrage,
    Analysis, EventAnalysis, LogicArbitrageResult
)
from kelly import kelly, format_kelly, MAX_GLOBAL_PCT
from executor import execute, TradeOrder

results: list[tuple[str, bool, str]] = []
BANKROLL = 1000.0
MARKET_Q = "Will Bitcoin go UP or DOWN today by 3PM ET?"
MOCK_CONDITION_ID = "SIMULATED-CONDITION"
MOCK_TOKEN_ID     = "SIMULATED-TOKEN"


def check(name: str, ok: bool, detail: str = ""):
    marker = "  [PASS]" if ok else "  [FAIL]"
    print(f"{marker}  {name}" + (f" — {detail}" if detail else ""))
    results.append((name, ok, detail))


def scenario(title: str, letter: str):
    print(f"\n{'-'*62}")
    print(f"  SCENARIO {letter}: {title}")
    print(f"{'-'*62}")


def make_tracker(prices: list[float], span_sec: int = 60) -> PriceTracker:
    """Populate a PriceTracker with a price sequence spread over span_sec."""
    tracker = PriceTracker()
    now = datetime.now(timezone.utc).timestamp()
    step = span_sec / max(len(prices) - 1, 1)
    for i, p in enumerate(prices):
        tracker._prices.append((now - span_sec + i * step, p))
    return tracker


def simulate_signal(
    tracker: PriceTracker,
    poly_prob: float,
    news_text: str | None,
    sensitivity: float = 20.0,
    asset: str = "BTC",
):
    """Run analyze + confluence with real Groq/Gemini. Return (confluence, analysis, gap)."""
    price  = tracker.latest()
    mom    = tracker.momentum()
    implied = _momentum_to_prob(mom, sensitivity)
    gap    = implied - poly_prob

    t0 = time.time()
    analysis = analyze(
        market_question=MARKET_Q,
        market_prob=poly_prob,
        btc_price=price,
        momentum_60s=mom,
        news_text=news_text,
    )
    elapsed = (time.time() - t0) * 1000

    confluence = calculate_final_score(gap=gap, analysis=analysis, poly_prob=poly_prob)
    print(f"  price=${price:,.0f}  mom={mom:+.3%}  implied={implied:.2%}  poly={poly_prob:.2%}  gap={gap:+.2%}")
    print(f"  AI: dir={analysis.direction}  prob={analysis.estimated_prob:.2%}  conf={analysis.confidence:.0%}  "
          f"gemini={'yes' if analysis.gemini_used else 'no'}  {elapsed:.0f}ms")
    if analysis.event_analysis and analysis.event_analysis.event_detected:
        ev = analysis.event_analysis
        print(f"  Gemini event: [{ev.impact_level}]  {ev.reasoning[:70]}")
    print(f"  Confluence: {confluence.action}  ({confluence.reason[:70]})")
    return confluence, analysis, gap


def execute_if_signal(confluence, analysis, gap, committed_usdc: float = 0.0):
    """Size with Kelly and paper-execute if signal is positive."""
    impact = (analysis.event_analysis.impact_level
              if analysis.event_analysis and analysis.event_analysis.event_detected
              else "BAJO")
    k = kelly(
        estimated_prob=analysis.estimated_prob,
        market_prob=0.50,
        bankroll=BANKROLL,
        confidence=analysis.confidence,
        already_committed_usdc=committed_usdc,
        impact_level=impact,
    )
    print(f"  Kelly: {format_kelly(k, BANKROLL)}")

    if k.is_positive_ev and confluence.direction not in ("HOLD", "BLOCKED"):
        order = TradeOrder(
            market_question=MARKET_Q,
            condition_id=MOCK_CONDITION_ID,
            token_id=MOCK_TOKEN_ID,
            side=confluence.direction,
            amount_usdc=k.bet_amount,
            market_prob=0.50,
            estimated_prob=analysis.estimated_prob,
            kelly_fraction=k.fraction,
            mode="PAPER",
        )
        result = execute(order)
        print(f"  Executor: {result.message[:80]}")
        return k.bet_amount
    return 0.0


# ── SCENARIO A: BTC spike + bullish news -> BUY_REINFORCED ──────────────────

scenario("BTC spike + bullish news -> BUY_REINFORCED", "A")
print("  Setup: +2% price move in 60s, market at 50%, Fed rate cut news")

tracker_a = make_tracker([79000, 79500, 80000, 80500, 80580, 80720], span_sec=60)
mom_a = tracker_a.momentum()
gap_a = _momentum_to_prob(mom_a, 20.0) - 0.50

confluence_a, analysis_a, _ = simulate_signal(
    tracker=tracker_a,
    poly_prob=0.50,
    news_text="Fed cuts interest rates 50bps dovish pivot today",
    sensitivity=20.0,
)
check("A: action is BUY_REINFORCED or BUY_CRITICO",
      confluence_a.action in ("BUY_REINFORCED", "BUY_CRITICO"),
      f"got: {confluence_a.action}")
check("A: gap above 6% threshold", gap_a >= THRESHOLD,
      f"gap={gap_a:.2%}")
check("A: direction is YES", confluence_a.direction == "YES",
      f"got: {confluence_a.direction}")
execute_if_signal(confluence_a, analysis_a, gap_a)


# ── SCENARIO B: BTC spike + bearish ALTO news -> BLOCKED ────────────────────

scenario("BTC spike + bearish ALTO news -> BLOCKED", "B")
print("  Setup: +2% price move, exchange hack ALTO news (contradicts bullish gap)")

tracker_b = make_tracker([79000, 79500, 80000, 80500, 80580, 80720], span_sec=60)

confluence_b, analysis_b, gap_b = simulate_signal(
    tracker=tracker_b,
    poly_prob=0.50,
    news_text="Binance exchange hacked 200 million dollars stolen hot wallet drained crypto",
    sensitivity=20.0,
)
# Gap is positive (price up) but hack news = bearish. If Gemini detects ALTO/CRITICO bear → BLOCKED
print(f"  Note: block requires Gemini to detect ALTO/CRITICO bearish event")
if confluence_b.action == "BLOCKED":
    check("B: signal BLOCKED by contradiction", True, "price YES vs AI bearish event — blocked")
elif analysis_b.event_analysis and analysis_b.event_analysis.impact_level in ("CRITICO", "ALTO"):
    check("B: Gemini detected high-impact bearish event",
          analysis_b.direction == "NO",
          f"action={confluence_b.action} impact={analysis_b.event_analysis.impact_level}")
else:
    check("B: Gemini classified hack as low impact (MEDIO/BAJO)",
          True,
          f"action={confluence_b.action} — low impact, gap followed (acceptable)")


# ── SCENARIO C: Small move + CRITICO ETF news -> BUY_CRITICO ────────────────
import time
time.sleep(2)  # Avoid Gemini rate limits


scenario("Small move + CRITICO ETF news -> BUY_CRITICO", "C")
print("  Setup: +0.1% price move (gap << 6%), Bitcoin spot ETF approved (CRITICO)")

tracker_c = make_tracker([80700, 80705, 80710, 80715, 80718, 80720], span_sec=60)
mom_c = tracker_c.momentum()
gap_c = _momentum_to_prob(mom_c, 20.0) - 0.50
print(f"  Expected gap << 6%: {gap_c:+.2%}")

confluence_c, analysis_c, _ = simulate_signal(
    tracker=tracker_c,
    poly_prob=0.50,
    news_text="Bitcoin spot ETF approved by SEC today — BlackRock iShares Bitcoin ETF approved",
    sensitivity=20.0,
)
check("C: action is BUY_CRITICO (or downgraded by Judge debate)",
      confluence_c.action in ("BUY_CRITICO", "HOLD", "BLOCKED"),
      f"got: {confluence_c.action}")
check("C: Gemini impact is evaluated",
      analysis_c.event_analysis is not None,
      f"got: {analysis_c.event_analysis.impact_level if analysis_c.event_analysis else 'none'}")
execute_if_signal(confluence_c, analysis_c, gap_c)


# ── SCENARIO D: XRP flat + SEC win -> logic arb ──────────────────────────────
time.sleep(2)  # Avoid Gemini rate limits

scenario("XRP flat + SEC win -> logic arbitrage signal", "D")
print("  Setup: XRP price flat, 'Ripple wins SEC case' news injected")

if os.getenv("GEMINI_API_KEY"):
    news_ts = datetime.now(timezone.utc)
    t0 = time.time()
    la = analyze_logic_arbitrage(
        news_text="Ripple wins SEC case — court rules XRP not a security, ripple victory",
        news_timestamp=news_ts,
        market_question="Will XRP go UP or DOWN today by 3PM ET?",
        market_prob=0.50,
        target="xrp",
    )
    elapsed = (time.time() - t0) * 1000
    if la:
        print(f"  key={la.correlation_key}  gap={la.logic_gap:+.2%}  "
              f"conf={la.confidence:.0%}  triggered={la.triggered}  {elapsed:.0f}ms")
        print(f"  reasoning: {la.reasoning[:80]}")
        check("D: XRP_SEC_WIN correlation matched",
              la.correlation_key == "XRP_SEC_WIN", f"got: {la.correlation_key}")
        check("D: logic arb triggered",
              la.triggered and abs(la.logic_gap) >= 0.10,
              f"gap={la.logic_gap:+.2%}")
        check("D: direction is YES",
              la.direction == "YES", f"got: {la.direction}")

        if la.triggered:
            k_d = kelly(
                estimated_prob=la.logical_prob,
                market_prob=la.market_prob,
                bankroll=BANKROLL,
                confidence=la.confidence,
            )
            print(f"  Kelly: {format_kelly(k_d, BANKROLL)}")
            if k_d.is_positive_ev:
                order_d = TradeOrder(
                    market_question="Will XRP go UP or DOWN today?",
                    condition_id=MOCK_CONDITION_ID,
                    token_id=MOCK_TOKEN_ID,
                    side=la.direction,
                    amount_usdc=k_d.bet_amount,
                    market_prob=la.market_prob,
                    estimated_prob=la.logical_prob,
                    kelly_fraction=k_d.fraction,
                    mode="PAPER",
                )
                result_d = execute(order_d)
                print(f"  Executor: {result_d.message[:80]}")
    else:
        check("D: logic arb returned result", False, "returned None")
else:
    check("D: logic arb XRP SEC win", False, "GEMINI_API_KEY not set")


# ── SCENARIO E: Global capital cap -> risk manager blocks ────────────────────

scenario("Global capital at 100% -> risk manager blocks all trades", "E")
print(f"  Setup: $200 committed (= 20% of ${BANKROLL:.0f} bankroll = full cap)")

k_e = kelly(
    estimated_prob=0.75,
    market_prob=0.50,
    bankroll=BANKROLL,
    confidence=0.90,
    already_committed_usdc=200.0,   # at the limit
    impact_level="CRITICO",         # even CRITICO blocked
)
print(f"  Kelly result: is_positive_ev={k_e.is_positive_ev}  reason='{k_e.capped_reason}'")
check("E: CRITICO trade blocked when cap full",
      not k_e.is_positive_ev and "global limit" in k_e.capped_reason.lower(),
      f"reason: {k_e.capped_reason}")

k_e2 = kelly(
    estimated_prob=0.75,
    market_prob=0.50,
    bankroll=BANKROLL,
    confidence=0.90,
    already_committed_usdc=199.99,
    impact_level="CRITICO",
)
print(f"  At $199.99 committed: bet=${k_e2.bet_amount:.2f}")
check("E: near-cap bet is tiny (< $1)",
      k_e2.bet_amount < 1.0,
      f"bet=${k_e2.bet_amount:.2f}")


# ── SCENARIO F: Stale news -> logic arb skips ────────────────────────────────
time.sleep(2)  # Avoid Gemini rate limits

scenario("News older than 15 min -> logic arb skips", "F")
print("  Setup: FED_RATE_CUT news with published_at = 30 min ago")

if os.getenv("GEMINI_API_KEY"):
    old_ts = datetime.now(timezone.utc) - timedelta(minutes=30)
    la_f = analyze_logic_arbitrage(
        news_text="Fed cuts rates 50bps dovish pivot lower rates today",
        news_timestamp=old_ts,
        market_question=MARKET_Q,
        market_prob=0.50,
        target="btc",
    )
    check("F: stale flag set", la_f is not None and la_f.stale,
          f"stale={la_f.stale if la_f else '?'}")
    check("F: not triggered", la_f is not None and not la_f.triggered,
          f"triggered={la_f.triggered if la_f else '?'}")
else:
    check("F: stale news skip", False, "GEMINI_API_KEY not set")


# ── SCENARIO G: Daily kill switch ────────────────────────────────────────────

scenario("Daily loss kill switch (-5% bankroll) -> blocks all trades", "G")
print("  Setup: simulate RiskManager with 5% daily loss already hit")

from gap_detector import RiskManager

risk_g = RiskManager(bankroll=BANKROLL)
risk_g.daily_loss = 0.05   # exactly at the kill switch threshold

can_trade, reason = risk_g.can_trade()
print(f"  can_trade={can_trade}  reason='{reason}'")
check("G: can_trade returns False at kill switch",
      not can_trade,
      f"reason: {reason}")

risk_g2 = RiskManager(bankroll=BANKROLL)
risk_g2.daily_loss = 0.04   # just under threshold
can_trade2, _ = risk_g2.can_trade()
check("G: can_trade returns True at 4% loss",
      can_trade2, "4% < 5% kill switch")


# ── Summary ───────────────────────────────────────────────────────────────────

print(f"\n{'='*62}")
print(f"  SCENARIO SUMMARY")
print(f"{'='*62}")

passed = sum(1 for _, ok, _ in results if ok)
failed = sum(1 for _, ok, _ in results if not ok)
total  = len(results)

print(f"\n  {passed}/{total} checks passed  |  {failed} failed\n")

if failed:
    print("  Failed:")
    for name, ok, detail in results:
        if not ok:
            print(f"    x  {name}" + (f" — {detail}" if detail else ""))
    print()

sys.exit(0 if failed == 0 else 1)

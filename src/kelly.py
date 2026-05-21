"""
Kelly criterion for position sizing with global multi-strategy capital limits.

Global cap: total committed across ALL strategies <= MAX_GLOBAL_PCT of bankroll.
Priority:   CRITICO events can use the full remaining available capital.
            Lower-impact events use at most half to leave room for higher priority.
"""

from dataclasses import dataclass, field


@dataclass
class KellyResult:
    fraction: float       # fraction of bankroll to bet (0.0 – MAX_KELLY)
    bet_amount: float     # USDC to bet
    expected_value: float
    is_positive_ev: bool
    capped_reason: str = ""


MAX_KELLY          = 0.25   # per-trade hard cap: never bet > 25% of bankroll
MIN_CONFIDENCE     = 0.55   # skip if model confidence < 55%
MIN_EDGE           = 0.03   # skip if edge < 3%
MAX_GLOBAL_PCT     = 1.00   # global cap: all open positions <= 100% of bankroll
PRIORITY_IMPACTS   = {"CRITICO"}  # these may claim the full available window


def kelly(
    estimated_prob: float,
    market_prob: float,
    bankroll: float,
    confidence: float,
    kelly_fraction: float      = 0.5,    # half-Kelly by default (safer)
    already_committed_usdc: float = 0.0, # total USDC in open positions across all strategies
    impact_level: str          = "BAJO", # from Gemini: BAJO/MEDIO/ALTO/CRITICO
) -> KellyResult:
    """
    Kelly criterion for binary prediction market with multi-strategy global cap.

    already_committed_usdc: sum of all open bets across BTC/ETH/SOL/Macro strategies.
    impact_level:           CRITICO events get priority access to remaining capital.

    Global cap logic:
      available_usdc = bankroll * MAX_GLOBAL_PCT - already_committed_usdc
      CRITICO: f_capped = min(f, available_usdc / bankroll)
      Others:  f_capped = min(f, available_usdc / bankroll * 0.5)  — reserve half for future CRITICO
    """
    if confidence < MIN_CONFIDENCE:
        return KellyResult(0.0, 0.0, 0.0, False, "confidence too low")

    edge = estimated_prob - market_prob
    if abs(edge) < MIN_EDGE:
        return KellyResult(0.0, 0.0, 0.0, False, "edge too small")

    if market_prob <= 0 or market_prob >= 1:
        return KellyResult(0.0, 0.0, 0.0, False, "invalid market prob")

    # Global capital available
    available_usdc = bankroll * MAX_GLOBAL_PCT - already_committed_usdc
    if available_usdc <= 0:
        return KellyResult(0.0, 0.0, 0.0, False,
                           f"global limit: ${already_committed_usdc:.2f} committed")

    available_fraction = available_usdc / bankroll

    # Kelly formula
    b = (1.0 / market_prob) - 1.0
    p = estimated_prob
    q = 1.0 - p
    full_kelly = (p * b - q) / b

    if full_kelly <= 0:
        return KellyResult(0.0, 0.0, 0.0, False, "negative full Kelly")

    f = full_kelly * kelly_fraction

    # Apply per-trade cap (MAX_KELLY)
    f = min(f, MAX_KELLY)

    # Apply global cap with priority
    if impact_level in PRIORITY_IMPACTS:
        # CRITICO: can use all remaining available capital
        f = min(f, available_fraction)
        capped_reason = "" if f == full_kelly * kelly_fraction else f"global cap (CRITICO priority)"
    else:
        # Reserve half for potential higher-priority events
        f = min(f, available_fraction * 0.5)
        capped_reason = "" if f == full_kelly * kelly_fraction else f"global cap (50% reserve for CRITICO)"

    if f <= 0:
        return KellyResult(0.0, 0.0, 0.0, False, "available capital too small")

    bet_amount = round(bankroll * f, 2)
    ev = (p * b - q)

    return KellyResult(
        fraction=round(f, 4),
        bet_amount=bet_amount,
        expected_value=round(ev, 4),
        is_positive_ev=ev > 0,
        capped_reason=capped_reason,
    )


def format_kelly(result: KellyResult, bankroll: float) -> str:
    if not result.is_positive_ev:
        reason = f" ({result.capped_reason})" if result.capped_reason else ""
        return f"No trade — negative EV or insufficient edge/confidence{reason}"
    cap_note = f"  [{result.capped_reason}]" if result.capped_reason else ""
    return (
        f"Bet {result.fraction:.2%} of bankroll = ${result.bet_amount:,.2f} USDC "
        f"(EV={result.expected_value:+.4f}){cap_note}"
    )

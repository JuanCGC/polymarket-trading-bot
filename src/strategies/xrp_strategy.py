"""
XRP Strategy — thin subclass of CryptoStrategy with XRP-specific configuration.

Key differences from BTC/ETH/SOL:
  - momentum_sensitivity=30 (XRP is ~50% more volatile than BTC; +1% move → ~80% implied prob)
  - asset_keywords includes "ripple" to catch SEC legal verdict markets on Polymarket
  - Logic arb uses XRP-specific correlations: XRP_SEC_WIN/LOSE, XRP_ADOPTION, XRP_LISTING
  - Also inherits macro correlations: FED_RATE_CUT, RISK_OFF, etc. (via _MACRO_KEYS fallback)

Kelly: XRP participates in the same global 20% bankroll cap as BTC/ETH/SOL.
This is intentional — the cap protects total exposure across all assets combined.

Polymarket XRP markets it finds:
  - "XRP Up or Down — [date]"
  - "Will XRP reach $X by [date]?"
  - "Will Ripple win the SEC lawsuit?"
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from strategies.crypto_strategy import CryptoStrategy


class XRPStrategy(CryptoStrategy):
    """
    XRP/Ripple strategy. Connects to XRPUSDT on Binance, searches Polymarket
    for XRP price and legal verdict markets. Higher momentum sensitivity than BTC.
    """

    def __init__(self):
        super().__init__(
            symbol="XRPUSDT",
            asset_name="XRP",
            asset_keywords=["xrp", "ripple"],
            momentum_sensitivity=30.0,
        )

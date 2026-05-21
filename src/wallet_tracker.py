"""
Smart Wallet Tracker — two-layer sentiment signal for long-duration markets.

Layer 1 (immediate): whale + conviction detection
  - Whale: wallet raw USDC in one direction > WHALE_MIN_USDC ($100) → 1.5x weight
  - Conviction: same wallet bet same direction 3+ times → 1.3x weight
  - Compound (whale + conviction) → 2.0x weight

Layer 2 (historical): cross-market WR tracking
  - Activated after wallet has MIN_MARKETS_FOR_WR resolved markets
  - WR >= SMART_WR_THRESHOLD (65%) → 2.0x weight
  - WR <= DUMB_WR_THRESHOLD  (35%) → 0.5x weight (contrarian signal)
  - DB: logs/wallet_stats.json — updated when markets resolve via record_market_resolution()

NOT used for BTC5M (2min API lag > 5min window).
"""

import json
import math
import os
import time
import requests
from dataclasses import dataclass
from datetime import datetime, timezone


SENTIMENT_CACHE_SEC   = 120
MIN_VOLUME_USDC       = 50.0
MIN_TRADES            = 3
MIN_TRADE_USDC        = 5.0
DECAY_HALF_LIFE_MIN   = 30.0
SIGNAL_THRESHOLD      = 0.60

WHALE_MIN_USDC        = 100.0  # raw USDC threshold for whale status
CONVICTION_MIN_BETS   = 3      # same-direction bet count for conviction
SMART_WR_THRESHOLD    = 0.65   # WR >= 65% → smart wallet (2x)
DUMB_WR_THRESHOLD     = 0.35   # WR <= 35% → contrarian wallet (0.5x)
MIN_MARKETS_FOR_WR    = 5      # minimum resolved markets to trust WR

WALLET_DB_PATH = os.path.join("logs", "wallet_stats.json")
SENTIMENT_LOG  = os.path.join("logs", "sentiment_log.jsonl")


@dataclass
class MarketSentiment:
    direction:    str    # "YES" | "NO" | "NEUTRAL"  (volume-weighted)
    confidence:   float  # 0.0-1.0
    yes_vol:      float  # time-decayed + wallet-weighted YES volume
    no_vol:       float
    trade_count:  int
    whale_signal: str    # "YES" | "NO" | "NEUTRAL"  (Layer 1)
    smart_signal: str    # "YES" | "NO" | "NEUTRAL"  (Layer 2, WR-known wallets)
    from_cache:   bool = False

    def agrees_with(self, our_direction: str) -> bool:
        return self.direction != "NEUTRAL" and self.direction == our_direction

    def opposes(self, our_direction: str) -> bool:
        return self.direction != "NEUTRAL" and self.direction != our_direction

    def best_signal(self) -> str:
        """Returns the highest-confidence signal: smart > whale > volume."""
        if self.smart_signal != "NEUTRAL":
            return self.smart_signal
        if self.whale_signal != "NEUTRAL":
            return self.whale_signal
        return self.direction


def _decay_weight(trade_ts: float, now: float) -> float:
    """Exponential time-decay. Half-life = DECAY_HALF_LIFE_MIN minutes."""
    age_min = (now - trade_ts) / 60.0
    return math.exp(-age_min * math.log(2) / DECAY_HALF_LIFE_MIN)


_NEUTRAL_SENTIMENT = MarketSentiment("NEUTRAL", 0.0, 0.0, 0.0, 0, "NEUTRAL", "NEUTRAL")


class SmartWalletTracker:
    """Sentiment tracker with whale detection (Layer 1) and WR weighting (Layer 2)."""

    def __init__(self):
        self._cache: dict[str, tuple[MarketSentiment, float]] = {}
        self._db: dict = self._load_db()

    # ── DB persistence ────────────────────────────────────────────────────────

    def _load_db(self) -> dict:
        try:
            if os.path.exists(WALLET_DB_PATH):
                with open(WALLET_DB_PATH, encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def _save_db(self):
        try:
            os.makedirs("logs", exist_ok=True)
            tmp = WALLET_DB_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._db, f, indent=2)
            os.replace(tmp, WALLET_DB_PATH)
        except Exception:
            pass

    # ── Layer 2: wallet WR scoring ────────────────────────────────────────────

    def _wr_weight(self, wallet: str) -> float:
        """Returns weight multiplier from historical WR. 1.0 = unknown/insufficient data."""
        stats = self._db.get(wallet)
        if not stats:
            return 1.0
        total = stats.get("wins", 0) + stats.get("losses", 0)
        if total < MIN_MARKETS_FOR_WR:
            return 1.0
        wr = stats["wins"] / total
        if wr >= SMART_WR_THRESHOLD:
            return 2.0
        if wr <= DUMB_WR_THRESHOLD:
            return 0.5
        return 1.0

    def wallet_count(self) -> int:
        return len(self._db)

    def smart_wallet_count(self) -> int:
        count = 0
        for s in self._db.values():
            total = s.get("wins", 0) + s.get("losses", 0)
            if total >= MIN_MARKETS_FOR_WR and s["wins"] / total >= SMART_WR_THRESHOLD:
                count += 1
        return count

    # ── Market resolution recording ───────────────────────────────────────────

    def record_market_resolution(self, condition_id: str, winner_outcome_index: int):
        """
        Called when a market resolves. Fetches all trades, records each wallet's W/L.
        winner_outcome_index: 0 = YES/UP wins, 1 = NO/DOWN wins.
        """
        if not condition_id:
            return
        try:
            r = requests.get(
                "https://data-api.polymarket.com/trades",
                params={"conditionId": condition_id, "limit": 500},
                timeout=10,
            )
            if r.status_code != 200:
                return
            trades = r.json() or []
        except Exception:
            return

        # Net USDC per wallet per outcomeIndex (0=YES, 1=NO)
        wallet_positions: dict[str, dict[int, float]] = {}
        for t in trades:
            wallet = t.get("proxyWallet", "")
            if not wallet or t.get("side") != "BUY":
                continue
            price = float(t.get("price", 0) or 0)
            size  = float(t.get("size",  0) or 0)
            idx   = t.get("outcomeIndex")
            if idx is None:
                continue
            idx   = int(idx)
            usdc  = size * price
            if usdc < MIN_TRADE_USDC:
                continue
            if wallet not in wallet_positions:
                wallet_positions[wallet] = {}
            wallet_positions[wallet][idx] = wallet_positions[wallet].get(idx, 0.0) + usdc

        updated = 0
        for wallet, positions in wallet_positions.items():
            yes_usdc = positions.get(0, 0.0)
            no_usdc  = positions.get(1, 0.0)
            if yes_usdc == 0 and no_usdc == 0:
                continue
            dominant_idx = 0 if yes_usdc >= no_usdc else 1
            won          = (dominant_idx == winner_outcome_index)
            total_usdc   = yes_usdc + no_usdc

            if wallet not in self._db:
                self._db[wallet] = {"wins": 0, "losses": 0, "total_usdc": 0.0, "last_seen": ""}
            entry = self._db[wallet]
            if won:
                entry["wins"]   += 1
            else:
                entry["losses"] += 1
            entry["total_usdc"] = round(entry.get("total_usdc", 0) + total_usdc, 2)
            entry["last_seen"]  = datetime.now(timezone.utc).isoformat()
            updated += 1

        if updated:
            self._save_db()
            print(f"  [SMART-WALLET] Recorded {updated} wallets for resolved market")

    # ── Sentiment computation ─────────────────────────────────────────────────

    def get_sentiment(self, condition_id: str) -> MarketSentiment:
        now = time.time()
        if condition_id in self._cache:
            cached, ts = self._cache[condition_id]
            if now - ts < SENTIMENT_CACHE_SEC:
                cached.from_cache = True
                return cached

        sentiment = self._compute(condition_id, now)
        self._cache[condition_id] = (sentiment, now)
        return sentiment

    def _fetch_trades(self, condition_id: str) -> list:
        try:
            r = requests.get(
                "https://data-api.polymarket.com/trades",
                params={"conditionId": condition_id, "limit": 200},
                timeout=8,
            )
            if r.status_code == 200:
                return r.json() or []
        except Exception:
            pass
        return []

    def _compute(self, condition_id: str, now: float) -> MarketSentiment:
        trades = self._fetch_trades(condition_id)

        # Per-wallet accumulation
        # yes_raw/no_raw: non-decayed for whale detection
        # yes_w/no_w: time-decayed for signal direction
        wallets: dict[str, dict] = {}
        valid = 0

        for t in trades:
            if t.get("side") != "BUY":
                continue

            wallet  = t.get("proxyWallet") or "__unknown__"
            price   = float(t.get("price", 0) or 0)
            size    = float(t.get("size",  0) or 0)
            ts      = float(t.get("timestamp", now) or now)
            idx     = t.get("outcomeIndex")
            outcome = t.get("outcome", "").lower()

            raw_usdc = size * price
            if raw_usdc < MIN_TRADE_USDC:
                continue

            # Determine YES/NO from outcomeIndex (preferred) or outcome string
            if idx is not None:
                is_yes = int(idx) == 0
                is_no  = int(idx) == 1
            else:
                is_yes = "yes" in outcome or "up" in outcome
                is_no  = "no"  in outcome or "down" in outcome

            if not is_yes and not is_no:
                continue

            decay    = _decay_weight(ts, now)
            weighted = raw_usdc * decay

            if wallet not in wallets:
                wallets[wallet] = {
                    "yes_raw": 0.0, "no_raw":  0.0,
                    "yes_w":   0.0, "no_w":    0.0,
                    "yes_bets": 0,  "no_bets":  0,
                }
            w = wallets[wallet]
            if is_yes:
                w["yes_raw"]  += raw_usdc
                w["yes_w"]    += weighted
                w["yes_bets"] += 1
            else:
                w["no_raw"]   += raw_usdc
                w["no_w"]     += weighted
                w["no_bets"]  += 1
            valid += 1

        if valid < MIN_TRADES:
            return MarketSentiment("NEUTRAL", 0.0, 0.0, 0.0, valid, "NEUTRAL", "NEUTRAL")

        # Aggregate volumes with Layer 1 + Layer 2 multipliers
        yes_vol = no_vol = 0.0
        smart_yes = smart_no = 0.0    # only WR-known wallets
        whale_yes_raw = whale_no_raw = 0.0  # raw USDC from whale wallets only

        for wallet, w in wallets.items():
            # ── Layer 1: whale + conviction ──────────────────────────────────
            dominant_raw  = max(w["yes_raw"], w["no_raw"])
            dominant_bets = w["yes_bets"] if w["yes_raw"] >= w["no_raw"] else w["no_bets"]

            is_whale     = dominant_raw >= WHALE_MIN_USDC
            is_conviction = dominant_bets >= CONVICTION_MIN_BETS

            if is_whale and is_conviction:
                l1_mult = 2.0
            elif is_whale:
                l1_mult = 1.5
            elif is_conviction:
                l1_mult = 1.3
            else:
                l1_mult = 1.0

            # ── Layer 2: historical WR ────────────────────────────────────────
            l2_mult = self._wr_weight(wallet)

            final_mult = l1_mult * l2_mult

            yes_vol += w["yes_w"] * final_mult
            no_vol  += w["no_w"]  * final_mult

            # Smart signal: only wallets with WR weight != 1.0
            if l2_mult != 1.0:
                smart_yes += w["yes_w"] * l2_mult
                smart_no  += w["no_w"]  * l2_mult

            # Whale signal: raw USDC from whale wallets
            if is_whale:
                whale_yes_raw += w["yes_raw"]
                whale_no_raw  += w["no_raw"]

        total = yes_vol + no_vol
        if total < MIN_VOLUME_USDC:
            return MarketSentiment("NEUTRAL", 0.0, round(yes_vol, 2), round(no_vol, 2),
                                   valid, "NEUTRAL", "NEUTRAL")

        yes_ratio = yes_vol / total
        no_ratio  = no_vol  / total

        if yes_ratio >= SIGNAL_THRESHOLD:
            direction, confidence = "YES", yes_ratio
        elif no_ratio >= SIGNAL_THRESHOLD:
            direction, confidence = "NO", no_ratio
        else:
            direction, confidence = "NEUTRAL", max(yes_ratio, no_ratio)

        # Whale signal (Layer 1 only)
        whale_total = whale_yes_raw + whale_no_raw
        if whale_total >= MIN_VOLUME_USDC:
            wr = whale_yes_raw / whale_total
            if wr >= SIGNAL_THRESHOLD:
                whale_signal = "YES"
            elif (1 - wr) >= SIGNAL_THRESHOLD:
                whale_signal = "NO"
            else:
                whale_signal = "NEUTRAL"
        else:
            whale_signal = "NEUTRAL"

        # Smart signal (Layer 2 only)
        smart_total = smart_yes + smart_no
        if smart_total >= MIN_VOLUME_USDC:
            sr = smart_yes / smart_total
            if sr >= SIGNAL_THRESHOLD:
                smart_signal = "YES"
            elif (1 - sr) >= SIGNAL_THRESHOLD:
                smart_signal = "NO"
            else:
                smart_signal = "NEUTRAL"
        else:
            smart_signal = "NEUTRAL"

        return MarketSentiment(
            direction=direction,
            confidence=round(confidence, 3),
            yes_vol=round(yes_vol, 2),
            no_vol=round(no_vol, 2),
            trade_count=valid,
            whale_signal=whale_signal,
            smart_signal=smart_signal,
        )


def log_sentiment_decision(condition_id: str, market: str,
                           sentiment: "MarketSentiment",
                           our_direction: str, boost: float):
    """Log sentiment decisions for later calibration."""
    try:
        os.makedirs("logs", exist_ok=True)
        rec = {
            "ts":           datetime.now(timezone.utc).isoformat(),
            "condition_id": condition_id,
            "market":       market[:60],
            "sentiment":    sentiment.direction,
            "confidence":   sentiment.confidence,
            "yes_vol":      sentiment.yes_vol,
            "no_vol":       sentiment.no_vol,
            "trades":       sentiment.trade_count,
            "whale_signal": sentiment.whale_signal,
            "smart_signal": sentiment.smart_signal,
            "our_dir":      our_direction,
            "boost":        boost,
            "agreement":    sentiment.agrees_with(our_direction),
        }
        with open(SENTIMENT_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass


# ── Module-level singleton ────────────────────────────────────────────────────

_tracker = SmartWalletTracker()


def get_market_sentiment(condition_id: str) -> MarketSentiment:
    if not condition_id:
        return MarketSentiment("NEUTRAL", 0.0, 0.0, 0.0, 0, "NEUTRAL", "NEUTRAL")
    return _tracker.get_sentiment(condition_id)


def record_market_resolution(condition_id: str, winner_outcome_index: int):
    """Called by position_manager when a market resolves. Updates wallet WR database."""
    _tracker.record_market_resolution(condition_id, winner_outcome_index)


def get_tracker_stats() -> dict:
    return {
        "total_wallets": _tracker.wallet_count(),
        "smart_wallets": _tracker.smart_wallet_count(),
    }

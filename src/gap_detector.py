"""
Orchestrator. Runs BTC, ETH, SOL, Macro, and Sports strategies in parallel.
All strategies share one RiskManager (global bankroll cap).
Each strategy has its own tagged log prefix.
"""

import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timezone, timedelta

# Suppress py_clob_client_v2 404/error logs — we handle those exceptions ourselves
_poly_logger = logging.getLogger("py_clob_client_v2")
_poly_logger.setLevel(logging.CRITICAL)
_poly_logger.propagate = False

def _et_today() -> str:
    """Current date in ET (EDT=UTC-4 Mar-Nov, EST=UTC-5 otherwise)."""
    month = datetime.now(timezone.utc).month
    et_offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)
    return datetime.now(timezone(et_offset)).strftime("%Y-%m-%d")
from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(__file__))

from strategies.base import Signal
from strategies.crypto_strategy import CryptoStrategy
from strategies.xrp_strategy import XRPStrategy
from strategies.sports_strategy import SportsStrategy
from strategies.macro_strategy import MacroStrategy
from strategies.btc_5min_strategy import BTC5MinStrategy
from kelly import kelly, format_kelly, MAX_GLOBAL_PCT
from executor import execute, TradeOrder, check_slippage
from news_monitor import NewsAutomation
from position_manager import record_buy, scan_positions, load_positions, backfill_position_targets
from wallet_tracker import get_market_sentiment, log_sentiment_decision

BANKROLL_USDC  = float(os.getenv("BANKROLL_USDC", "100.0"))
NEWS_INTERVAL  = int(os.getenv("NEWS_INTERVAL_SEC", "60"))
STATS_INTERVAL = 30

_ERROR_LOG = os.path.join("logs", "errors.jsonl")

def _log_error(tag: str, error, context: str = ""):
    try:
        os.makedirs("logs", exist_ok=True)
        rec = {
            "ts":      datetime.now(timezone.utc).isoformat(),
            "time":    datetime.now().strftime("%H:%M:%S"),
            "tag":     tag,
            "error":   str(error)[:300],
            "context": context[:100],
        }
        with open(_ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass
BANKROLL_FILE      = os.path.join("logs", "bankroll.json")
STRATEGY_CFG_FILE  = os.path.join("logs", "strategy_config.json")

_strategy_cfg_cache: dict = {}
_strategy_cfg_ts: float = 0.0

def _strategy_enabled(tag: str) -> bool:
    """Cache strategy_config.json for 10s — avoids blocking event loop on every tick."""
    global _strategy_cfg_cache, _strategy_cfg_ts
    import time as _time_mod
    now = _time_mod.monotonic()
    if now - _strategy_cfg_ts > 10:
        try:
            with open(STRATEGY_CFG_FILE, encoding="utf-8") as f:
                _strategy_cfg_cache = json.load(f)
            _strategy_cfg_ts = now
        except Exception:
            pass
    return _strategy_cfg_cache.get(tag, True)
BET_FRACTION   = float(os.getenv("5MIN_BET_FRACTION", "0.005"))  # half-Kelly=0.10, quarter=0.05
KELLY_FRACTION = float(os.getenv("KELLY_FRACTION",   "0.50"))   # applies to all non-5min strategies


# ── Stats tracker ─────────────────────────────────────────────────────────────

class StatsTracker:
    def __init__(self, bankroll: float):
        self.bankroll          = bankroll
        self.start_time        = datetime.now()
        self.trades: list[dict] = []   # last 15 for display only
        self.gaps_detected     = 0
        self.gaps_skipped      = 0
        # cumulative counters (survive truncation of self.trades)
        self.trades_today      = 0
        self.yes_count         = 0
        self.no_count          = 0
        self.gemini_count      = 0
        self.logic_count       = 0
        self.critico_count     = 0
        self.reinforced_count  = 0
        self.total_bet_usdc    = 0.0
        self._last_stats_print  = 0.0
        self._last_status_write = 0.0
        self._history_writes    = 0
        self.strategy_status: dict[str, str] = {}
        self.prob_snapshot:   dict[str, dict] = {}   # tag -> {market_prob, implied_prob, price}

    @classmethod
    def from_disk(cls, bankroll: float) -> "StatsTracker":
        """Restore today's counters from status.json so restarts don't reset signal breakdown."""
        tracker = cls(bankroll=bankroll)
        today = _et_today()
        try:
            with open(os.path.join("logs", "status.json"), encoding="utf-8") as f:
                data = json.load(f)
            ts = datetime.fromisoformat(data["timestamp"])
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            month = ts.month
            et_offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)
            if ts.astimezone(timezone(et_offset)).strftime("%Y-%m-%d") == today:
                tracker.trades          = data.get("last_trades", [])
                tracker.gaps_detected   = data.get("gaps_detected", 0)
                tracker.gaps_skipped    = data.get("gaps_skipped", 0)
                tracker.trades_today    = data.get("trades_today", 0)
                tracker.yes_count       = data.get("yes_count", 0)
                tracker.no_count        = data.get("no_count", 0)
                tracker.gemini_count    = data.get("gemini_count", 0)
                tracker.logic_count     = data.get("logic_count", 0)
                tracker.critico_count   = data.get("critico_count", 0)
                tracker.reinforced_count = data.get("reinforced_count", 0)
                tracker.total_bet_usdc  = data.get("total_bet", 0.0)
                print(f"[STATS] Restored from disk: {tracker.trades_today} trades, "
                      f"{tracker.gaps_detected} gaps, {tracker.reinforced_count} reinforced")
        except Exception:
            pass
        return tracker

    def reset_daily(self, new_bankroll: float):
        self.bankroll         = new_bankroll
        self.trades           = []
        self.gaps_detected    = 0
        self.gaps_skipped     = 0
        self.trades_today     = 0
        self.yes_count        = 0
        self.no_count         = 0
        self.gemini_count     = 0
        self.logic_count      = 0
        self.critico_count    = 0
        self.reinforced_count = 0
        self.total_bet_usdc   = 0.0

    def record_trade(self, signal: Signal, bet_usdc: float, side: str):
        action = signal.metadata.get("confluence_action", "")
        if not action and signal.metadata.get("is_logic_arb"):
            action = f"LOGIC:{signal.metadata.get('correlation_key','')}"
        entry = {
            "time":    datetime.now().strftime("%H:%M:%S"),
            "tag":     signal.metadata.get("tag", signal.strategy_type.upper()),
            "market":  signal.market_question[:45],
            "side":    side,
            "bet":     bet_usdc,
            "prob":    signal.estimated_prob,
            "gap":     signal.gap,
            "gemini":  signal.metadata.get("gemini_used", False),
            "impact":  signal.metadata.get("gemini_impact"),
            "action":  action,
        }
        self.trades.append(entry)
        self.trades_today     += 1
        self.total_bet_usdc   += bet_usdc
        self.yes_count        += 1 if side == "YES" else 0
        self.no_count         += 1 if side == "NO"  else 0
        self.gemini_count     += 1 if entry["gemini"] else 0
        self.logic_count      += 1 if "LOGIC"      in action else 0
        self.critico_count    += 1 if "CRITICO"    in action else 0
        self.reinforced_count += 1 if "REINFORCED" in action else 0

    def record_gap(self, tradeable: bool):
        if tradeable:
            self.gaps_detected += 1
        else:
            self.gaps_skipped += 1

    def total_bet(self) -> float:
        return sum(t["bet"] for t in self.trades)

    def uptime(self) -> str:
        delta = datetime.now() - self.start_time
        h, m = divmod(int(delta.total_seconds()), 3600)
        m, s = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    def should_print(self) -> bool:
        if any("connecting..." in s for s in self.strategy_status.values()):
            return False
        now = datetime.now(timezone.utc).timestamp()
        if now - self._last_stats_print >= STATS_INTERVAL:
            self._last_stats_print = now
            return True
        return False

    def print_panel(self, news_status: dict, committed_usdc: float):
        W = 70
        def sec(title):
            pad = (W - len(title) - 2) // 2
            print(f"\n{'='*pad} {title} {'='*(W - pad - len(title) - 2)}")

        n                = self.trades_today
        resolved_trades  = [t for t in self.trades if t.get("side")]
        wins             = sum(1 for t in resolved_trades if t.get("win") is True)
        losses           = sum(1 for t in resolved_trades if t.get("win") is False)
        wr               = wins / max(wins + losses, 1)
        net_pnl          = sum(t.get("pnl", 0) for t in resolved_trades if "pnl" in t)
        ts               = datetime.now().strftime("%H:%M:%S")
        _mode            = "LIVE" if os.getenv("LIVE_TRADING", "false").lower() == "true" else "PAPER"
        gemini           = "active" if os.getenv("GEMINI_API_KEY") else "inactive"

        print(f"\n{'='*W}")
        print(f"  {ts}  |  uptime {self.uptime()}  |  Polymarket Bot v2  [{_mode}]")
        print(f"{'='*W}")

        # ── RISK ─────────────────────────────────────────────────────────────
        sec("RISK")
        pnl_sign  = f"+${net_pnl:.2f}" if net_pnl >= 0 else f"-${abs(net_pnl):.2f}"
        pnl_pct   = net_pnl / max(self.bankroll - net_pnl, 1) * 100
        wr_str    = f"{wr:.0%}" if (wins + losses) > 0 else "—"
        sess_tgt  = float(os.getenv("5MIN_SESSION_PROFIT", "0.10"))
        sess_stop = float(os.getenv("5MIN_SESSION_STOP", "0.05"))
        print(f"  Bankroll  ${self.bankroll:,.2f}  |  Session {pnl_sign} ({pnl_pct:+.1f}%)  |  WR {wr_str} ({wins}W/{losses}L)")
        print(f"  Trades    {n} today  |  Committed ${committed_usdc:.2f}  |  Available ${max(0.0, self.bankroll * MAX_GLOBAL_PCT - committed_usdc):.2f}")
        print(f"  Kelly     {BET_FRACTION:.0%}/trade  |  +{sess_tgt:.0%} target  -{sess_stop:.0%} floor  |  Gemini {gemini}")

        # ── STRATEGIES ───────────────────────────────────────────────────────
        sec("STRATEGIES")
        _order = ["BTC5M-STRAT", "BTC-STRAT", "ETH-STRAT", "SOL-STRAT", "XRP-STRAT", "MACRO-STRAT"]
        for tag in _order:
            if tag in self.strategy_status:
                line = self.strategy_status[tag]
                # Strip tag prefix for cleaner display
                clean = line.replace(f"[{tag}] ", "").replace(f"[{tag}]", "")
                label = tag.replace("-STRAT", "").ljust(6)
                print(f"  {label}  {clean[:65]}")

        # ── NEWS ─────────────────────────────────────────────────────────────
        sec("NEWS")
        last_called = news_status.get("source_last_called", {})
        last_src    = news_status.get("last_source", "?")
        ago         = last_called.get(last_src, "?")
        print(f"  {news_status.get('total_injected',0)} injected  |  last: {last_src} ({ago})")
        for t in self.trades[-3:]:
            if t.get("market"):
                side = t.get("side","?")
                res  = "WIN" if t.get("win") else ("LOSS" if t.get("win") is False else "...")
                print(f"  {t['time']}  {side:3}  {res:4}  {t['market'][:45]}")

        print(f"{'='*W}\n")
        self._write_status_json(news_status, committed_usdc)

    def _write_status_json(self, news_status: dict, committed_usdc: float):
        """Write current bot state to logs/status.json for the dashboard."""
        data   = {
            "timestamp":       datetime.now(timezone.utc).isoformat(),
            "uptime":          self.uptime(),
            "strategies":      dict(self.strategy_status),
            "bankroll":        self.bankroll,
            "committed":       round(committed_usdc, 2),
            "available":       round(max(0.0, self.bankroll * MAX_GLOBAL_PCT - committed_usdc), 2),
            "global_limit":    round(self.bankroll * MAX_GLOBAL_PCT, 2),
            "trades_today":    self.trades_today,
            "yes_count":       self.yes_count,
            "no_count":        self.no_count,
            "total_bet":       round(self.total_bet_usdc, 2),
            "gaps_detected":   self.gaps_detected,
            "gaps_skipped":    self.gaps_skipped,
            "gemini_count":    self.gemini_count,
            "logic_count":     self.logic_count,
            "critico_count":   self.critico_count,
            "reinforced_count": self.reinforced_count,
            "last_trades":     self.trades[-15:],
            "news":            news_status,
            "prob_snapshot":   self.prob_snapshot,
        }
        os.makedirs("logs", exist_ok=True)
        tmp = os.path.join("logs", "status.tmp.json")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, os.path.join("logs", "status.json"))
        except Exception:
            pass
        # Append compact prob history for the chart (one line per write)
        try:
            ts_short = datetime.now().strftime("%H:%M:%S")
            hist_line = {"t": ts_short}
            for tag, snap in self.prob_snapshot.items():
                short = tag.replace("-STRAT", "")
                hist_line[short] = [
                    round(snap.get("market_prob", 0) * 100, 1),
                    round(snap.get("implied_prob", 0) * 100, 1),
                ]
            with open(os.path.join("logs", "prob_history.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(hist_line) + "\n")
            # Trim to last 600 lines (~50 min at 5s) every 100 writes
            self._history_writes += 1
            if self._history_writes % 100 == 0:
                hist_path = os.path.join("logs", "prob_history.jsonl")
                with open(hist_path, encoding="utf-8") as f:
                    lines = f.readlines()
                if len(lines) > 600:
                    with open(hist_path, "w", encoding="utf-8") as f:
                        f.writelines(lines[-600:])
        except Exception:
            pass


# ── Risk manager (shared across all strategies) ───────────────────────────────

class RiskManager:
    MAX_DAILY_LOSS_PCT  = float(os.getenv("MAX_DAILY_LOSS_PCT", "0.05"))
    MAX_POSITIONS       = 6    # BTC + ETH + SOL + XRP + MACRO + SPORTS

    def __init__(self, bankroll: float):
        self.bankroll           = bankroll
        self._starting_bankroll = bankroll   # fixed reference for daily_loss %
        self._net_pnl_usdc      = 0.0        # cumulative net PnL this session (wins offset losses)
        self.daily_loss         = 0.0        # fraction of starting bankroll lost (net basis)
        self.open_positions     = 0
        self.committed_usdc     = 0.0        # total USDC across all open positions
        self.trade_count        = 0

    @classmethod
    def from_disk(cls, default_bankroll: float) -> "RiskManager":
        """Load bankroll from disk regardless of date — always carry forward real balance."""
        today = _et_today()
        try:
            with open(BANKROLL_FILE, encoding="utf-8") as f:
                data = json.load(f)
            saved = float(data["bankroll"])
            label = "today" if data.get("date") == today else f"prev day {data.get('date')}"
            print(f"[RISK] Restored bankroll from disk: ${saved:,.2f} ({label})")
            return cls(bankroll=saved)
        except Exception:
            pass
        return cls(bankroll=default_bankroll)

    def _save_bankroll(self):
        try:
            os.makedirs("logs", exist_ok=True)
            today = _et_today()
            tmp = BANKROLL_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"date": today, "bankroll": round(self.bankroll, 6)}, f)
            os.replace(tmp, BANKROLL_FILE)
        except Exception:
            pass

    def available_capital(self) -> float:
        return max(0.0, self.bankroll * MAX_GLOBAL_PCT - self.committed_usdc)

    def can_trade(self) -> tuple[bool, str]:
        if self.daily_loss >= self.MAX_DAILY_LOSS_PCT:
            return False, f"kill switch: daily loss {self.daily_loss:.2%}"
        if self.open_positions >= self.MAX_POSITIONS:
            return False, f"max positions ({self.MAX_POSITIONS}) reached"
        if self.available_capital() <= 0:
            return False, f"global cap: ${self.committed_usdc:.2f} committed (max ${self.bankroll * MAX_GLOBAL_PCT:.2f})"
        return True, "ok"

    def record(self, bet_amount: float):
        self.open_positions += 1
        self.committed_usdc += bet_amount
        self.trade_count    += 1

    def release(self, usdc_committed: float, pnl_usdc: float):
        """Call when a position closes (TP/SL/resolve). Updates bankroll, loss tracker, and frees capital."""
        self.open_positions  = max(0, self.open_positions - 1)
        self.committed_usdc  = max(0.0, self.committed_usdc - usdc_committed)
        self.bankroll       += pnl_usdc
        self._net_pnl_usdc  += pnl_usdc
        self.daily_loss      = max(0.0, -self._net_pnl_usdc) / max(self._starting_bankroll, 1.0)
        self._save_bankroll()

    def reset_daily(self, open_positions_count: int = 0, open_positions_usdc: float = 0.0):
        """Reset daily counters at midnight. Reconciles with actual open positions from disk."""
        self._starting_bankroll = self.bankroll
        self._net_pnl_usdc      = 0.0
        self.daily_loss         = 0.0
        self.open_positions     = open_positions_count
        self.committed_usdc     = open_positions_usdc
        self.trade_count        = 0
        self._save_bankroll()


# ── Signal handler ────────────────────────────────────────────────────────────

def handle_signal(signal: Signal, risk: RiskManager, stats: StatsTracker):
    tag = signal.metadata.get("tag", signal.strategy_type.upper())

    ok, reason = risk.can_trade()
    if not ok:
        print(f"\r{' '*120}\r[SKIP:{tag}] {reason}")
        stats.record_gap(tradeable=False)
        _log_decision(tag, signal.market_question, "SKIP", f"Risk: {reason}",
                      signal.gap, signal.market_prob, signal.estimated_prob)
        return

    stats.record_gap(tradeable=True)
    meta = signal.metadata
    impact_level = meta.get("gemini_impact") or "BAJO"

    print(f"\n{'='*70}")
    print(f"[{tag}] GAP {signal.gap:+.2%} | {signal.market_question[:60]}")
    print(f"  est_prob={signal.estimated_prob:.2%} | market_prob={signal.market_prob:.2%} | conf={signal.confidence:.0%}")

    if signal.strategy_type == "crypto":
        gemini_tag = f" | Gemini [{meta.get('gemini_impact','–')}]" if meta.get("gemini_used") else ""
        asset      = meta.get("asset", "BTC")
        print(f"  {asset} ${meta.get('btc_price',0):,.0f} | mom {meta.get('momentum_60s',0):+.3%}{gemini_tag}")
        print(f"  {meta.get('reasoning','')[:90]}")
    elif signal.strategy_type in ("logic", "macro"):
        print(f"  [LOGIC ARB] {meta.get('correlation_key','')} — {meta.get('correlation_desc','')[:60]}")
        print(f"  News age: {meta.get('news_age_sec',0):.0f}s | "
              f"Logic gap: {meta.get('logic_gap',0):+.2%} | "
              f"macro_type: {meta.get('macro_type','n/a')}")
        print(f"  {meta.get('reasoning','')[:90]}")
    elif signal.strategy_type == "sports":
        print(f"  {meta.get('home_team')} vs {meta.get('away_team')} | xG home={meta.get('home_win_prob',0):.2%}")
        print(f"  kickoff: {meta.get('time_until_kickoff','?')} | local: {meta.get('paraguay_time','?')[:16]}")

    # ── Smart wallet sentiment (long-duration markets only) ──────────────────
    sentiment_boost = 1.0
    if signal.condition_id:
        try:
            sentiment = get_market_sentiment(signal.condition_id)
            if sentiment.trade_count >= 3:
                src = "(cached)" if sentiment.from_cache else ""
                direction = signal.direction

                # Priority: smart (WR-known wallets) > whale > general volume
                if sentiment.smart_signal != "NEUTRAL":
                    if sentiment.smart_signal == direction:
                        sentiment_boost = 1.25
                        label = f"SMART-WALLET CONFIRMS (WR-weighted)"
                    else:
                        sentiment_boost = 0.50
                        label = f"SMART-WALLET OPPOSES (WR-weighted)"
                elif sentiment.whale_signal != "NEUTRAL":
                    if sentiment.whale_signal == direction:
                        sentiment_boost = 1.20
                        label = "WHALE CONFIRMS"
                    else:
                        sentiment_boost = 0.55
                        label = "WHALE OPPOSES"
                elif sentiment.agrees_with(direction):
                    sentiment_boost = 1.15
                    label = "VOLUME CONFIRMS"
                elif sentiment.opposes(direction):
                    sentiment_boost = 0.60
                    label = "VOLUME OPPOSES"
                else:
                    label = "NEUTRAL"

                print(f"  [SMART] {label} {src} | "
                      f"vol={sentiment.direction}({sentiment.confidence:.0%}) "
                      f"whale={sentiment.whale_signal} smart={sentiment.smart_signal} | "
                      f"YES ${sentiment.yes_vol:.0f} / NO ${sentiment.no_vol:.0f} "
                      f"({sentiment.trade_count} trades)")
                log_sentiment_decision(signal.condition_id, signal.market_question,
                                       sentiment, direction, sentiment_boost)
        except Exception:
            pass

    # Direction-aware Kelly: flip probabilities for NO bets.
    # YES bet: buy YES token at market_prob → b = (1/market_prob) - 1
    # NO bet:  buy NO  token at (1-market_prob) → b = (1/(1-market_prob)) - 1
    # Using YES prices for NO bets makes EV appear negative even when edge is real.
    if signal.direction == "NO":
        kelly_est    = 1.0 - signal.estimated_prob
        kelly_market = max(0.01, 1.0 - signal.market_prob)
    else:
        kelly_est    = signal.estimated_prob
        kelly_market = signal.market_prob

    # Logic-arb and macro signals are high-confidence news-driven → at least MEDIO
    # so Kelly doesn't reserve 50% for CRITICO unnecessarily on these trades.
    effective_impact = impact_level
    if signal.strategy_type in ("logic", "macro") and impact_level == "BAJO":
        effective_impact = "MEDIO"

    k = kelly(
        estimated_prob=kelly_est,
        market_prob=kelly_market,
        bankroll=risk.bankroll,
        confidence=signal.confidence,
        kelly_fraction=KELLY_FRACTION,
        already_committed_usdc=risk.committed_usdc,
        impact_level=effective_impact,
    )
    # Apply volume sentiment multiplier to bet amount
    if sentiment_boost != 1.0:
        k.bet_amount = round(k.bet_amount * sentiment_boost, 2)
    print(f"  Kelly: {format_kelly(k, risk.bankroll)}")

    MIN_BET_USDC   = float(os.getenv("MIN_BET_USDC",           "1.0"))
    MIN_TOKEN_PRICE = float(os.getenv("5MIN_MIN_TOKEN_PRICE",  "0.40"))
    MAX_TOKEN_PRICE = float(os.getenv("5MIN_MAX_TOKEN_PRICE",  "0.75"))
    if k.is_positive_ev and signal.direction != "HOLD":
        # Token price band: 40-75¢. Outside = unfavorable risk/reward.
        token_price = (signal.market_prob if signal.direction == "YES"
                       else max(0.01, 1.0 - signal.market_prob))
        if token_price < MIN_TOKEN_PRICE or token_price > MAX_TOKEN_PRICE:
            label = "CHEAP_TOKEN" if token_price < MIN_TOKEN_PRICE else "EXPENSIVE_TOKEN"
            print(f"  [SKIP] {label}: token={token_price:.0%} outside [{MIN_TOKEN_PRICE:.0%}-{MAX_TOKEN_PRICE:.0%}]")
            stats.record_gap(tradeable=False)
            _log_decision(tag, signal.market_question, "SKIP",
                          f"{label}({token_price:.0%})",
                          signal.gap, signal.market_prob, signal.estimated_prob)
            return
        if k.bet_amount < MIN_BET_USDC:
            print(f"  [SKIP] Bet ${k.bet_amount:.2f} below minimum ${MIN_BET_USDC:.2f}")
            stats.record_gap(tradeable=False)
            _log_decision(tag, signal.market_question, "SKIP",
                          f"Bet ${k.bet_amount:.2f} < min ${MIN_BET_USDC:.2f}",
                          signal.gap, signal.market_prob, signal.estimated_prob)
            return
        # Check Slippage before execution
        if signal.token_id and signal.token_id != "mock_token_id":
            simulated_price = check_slippage(signal.token_id, signal.direction, k.bet_amount)
            if simulated_price is None:
                print(f"  [SLIPPAGE] Insufficient order book liquidity for ${k.bet_amount:,.2f}")
                stats.record_gap(tradeable=False)
                _log_decision(tag, signal.market_question, "SKIP",
                              f"Insufficient liquidity for ${k.bet_amount:.2f}",
                              signal.gap, signal.market_prob, signal.estimated_prob)
                return
            
            # Recalculate EV based on slippage — direction-aware (same logic as Kelly flip)
            # simulated_price is the token fill price (NO token price for NO bets)
            p_ev = 1.0 - signal.estimated_prob if signal.direction == "NO" else signal.estimated_prob
            b    = (1.0 / simulated_price) - 1.0 if simulated_price < 1.0 else 0
            new_ev = p_ev * b - (1.0 - p_ev)

            print(f"  [SLIPPAGE] Simulated avg price: {simulated_price:.4f} (original: {signal.market_prob:.4f}) | New EV: {new_ev:+.4f}")

            if new_ev <= 0:
                print(f"  [SLIPPAGE] Trade blocked — price slippage eliminated the mathematical edge.")
                stats.record_gap(tradeable=False)
                return

            # Convert token fill price → YES-equivalent market prob for order recording
            actual_market_prob = (1.0 - simulated_price) if signal.direction == "NO" else simulated_price
        else:
            actual_market_prob = signal.market_prob

        order = TradeOrder(
            market_question=signal.market_question,
            condition_id=signal.condition_id,
            token_id=signal.token_id,
            side=signal.direction,
            amount_usdc=k.bet_amount,
            market_prob=actual_market_prob,
            estimated_prob=signal.estimated_prob,
            kelly_fraction=k.fraction,
            mode="LIVE" if os.getenv("LIVE_TRADING", "false").lower() == "true" else "PAPER",
            tag=tag,
        )
        result = execute(order)
        print(f"  Executor: {result.message}")
        if result.success:
            # buy_price must be the token's actual price, not the YES-equivalent probability.
            # For NO bets: actual_market_prob = YES_prob, so NO token price = 1 - actual_market_prob.
            # Correct token price ensures shares = bet / token_price is right for P&L accounting.
            buy_price_tok = (
                1.0 - actual_market_prob if signal.direction == "NO"
                else actual_market_prob
            )
            record_buy(
                token_id=signal.token_id,
                market_question=signal.market_question,
                side=signal.direction,
                amount_usdc=k.bet_amount,
                buy_price=buy_price_tok,
                condition_id=signal.condition_id,
                tag=tag,
                gap=signal.gap,
                end_ts=float(signal.metadata.get("end_ts", 0.0)),
            )
            risk.record(k.bet_amount)
            stats.record_trade(signal, k.bet_amount, signal.direction)

    print("=" * 70)


DECISIONS_LOG = os.path.join("logs", "decisions.jsonl")
_DECISIONS_WRITE_COUNT = 0

def _log_decision(tag: str, market: str, action: str, reason: str,
                  gap: float = 0.0, poly_prob: float = 0.0,
                  implied_prob: float = 0.0, extra: dict | None = None):
    """Append one decision record to logs/decisions.jsonl for the dashboard."""
    global _DECISIONS_WRITE_COUNT
    try:
        os.makedirs("logs", exist_ok=True)
        record = {
            "time":         datetime.now().strftime("%H:%M:%S"),
            "ts":           datetime.now(timezone.utc).isoformat(),
            "tag":          tag,
            "market":       market[:55],
            "action":       action,
            "reason":       reason,
            "gap":          round(gap, 4),
            "poly_prob":    round(poly_prob, 4),
            "implied_prob": round(implied_prob, 4),
        }
        if extra:
            record.update(extra)
        with open(DECISIONS_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        _DECISIONS_WRITE_COUNT += 1
        # Trim every 50 writes instead of every write — avoids reading 500 lines per tick
        if _DECISIONS_WRITE_COUNT % 50 == 0:
            try:
                with open(DECISIONS_LOG, encoding="utf-8") as f:
                    lines = f.readlines()
                if len(lines) > 500:
                    with open(DECISIONS_LOG, "w", encoding="utf-8") as f:
                        f.writelines(lines[-500:])
            except Exception:
                pass
    except Exception:
        pass


# ── Dynamic Kelly calculator ──────────────────────────────────────────────────

_MIN_KELLY_SAMPLES    = int(os.getenv("5MIN_KELLY_MIN_SAMPLES", "10"))
_KELLY_FRACTION       = float(os.getenv("5MIN_KELLY_FRACTION",  "0.25"))  # quarter-Kelly
_SESSION_STOP         = float(os.getenv("5MIN_SESSION_STOP",    "0.05"))
_MIN_GAP_THRESHOLD    = float(os.getenv("5MIN_MIN_GAP",         "0.10"))  # min gap to trade (normal window)
_EARLY_MIN_GAP        = float(os.getenv("5MIN_EARLY_MIN_GAP",   "0.07"))  # min gap for early entry zone
_EARLY_MAX_SECS_GD    = int(os.getenv("5MIN_EARLY_MAX_SECS",    "0"))     # early entry ceiling (0=disabled)
_NORMAL_MAX_SECS_GD   = int(os.getenv("5MIN_MAX_SECS",          "250"))   # normal window upper bound


def _dynamic_bet_fraction(btc5m, entry_price: float = 0.52) -> float:
    """
    Compute Kelly bet fraction from observed win rate and actual entry price.
    Falls back to BET_FRACTION env var if insufficient data.
    Caps at SESSION_STOP_LOSS/2 so ratchet floor absorbs ≥2 losses.

    Binary Polymarket Kelly: f* = wr - (1-wr) * p / (1-p)
    Break-even WR equals entry price (0.60 entry → need 60% WR to have edge).
    Fixed proxy (0.52) over-sizes bets at high entry prices (65-75¢).
    """
    try:
        summary  = btc5m._pnl_summary() if btc5m else {}
        resolved = summary.get("resolved", 0)
        if resolved < _MIN_KELLY_SAMPLES:
            return BET_FRACTION   # not enough data yet
        win_rate   = summary.get("win_rate", 0.5)
        if entry_price <= 0.0 or entry_price >= 1.0:
            return BET_FRACTION   # invalid price → fallback, not a bad Kelly estimate
        p          = max(0.01, min(0.99, entry_price))
        full_kelly = max(0.0, win_rate - (1.0 - win_rate) * p / (1.0 - p))
        kelly      = full_kelly * _KELLY_FRACTION
        return max(BET_FRACTION, min(kelly, _SESSION_STOP))
    except Exception:
        return BET_FRACTION


# ── Intra-market arbitrage handler ───────────────────────────────────────────

_arb_cooldown: dict[str, float] = {}  # condition_id → last arb trade ts


async def handle_arb_trade(strategy, risk: RiskManager, stats: StatsTracker) -> bool:
    """
    Execute intra-market arb when YES_ask + NO_ask < ARB_THRESHOLD.
    Buys equal shares of both sides — guaranteed profit regardless of outcome.
    """
    tag = "BTC5M-ARB"
    market = strategy._current_market
    if not market:
        return False

    condition_id = market.get("conditionId", "")
    now = datetime.now(timezone.utc).timestamp()
    if now - _arb_cooldown.get(condition_id, 0) < 240:  # one arb per 4 minutes per window
        return False

    arb = await asyncio.get_running_loop().run_in_executor(None, strategy.check_arb)
    if not arb:
        return False

    token_id_yes, token_id_no, yes_ask, no_ask, profit_pct = arb
    sum_price = yes_ask + no_ask

    ok, reason = risk.can_trade()
    if not ok:
        return False

    arb_budget = min(float(os.getenv("ARB_MAX_USDC", "3.0")), risk.available_capital())
    if arb_budget < 1.0:
        return False

    shares   = arb_budget / sum_price
    yes_usdc = round(shares * yes_ask, 2)
    no_usdc  = round(shares * no_ask,  2)
    question = market.get("question", "")[:55]
    mode     = "LIVE" if os.getenv("LIVE_TRADING", "false").lower() == "true" else "PAPER"

    print(f"\r{' '*120}\r"
          f"[{datetime.now().strftime('%H:%M:%S')}] ARB >> "
          f"YES@{yes_ask:.2f} + NO@{no_ask:.2f} = {sum_price:.2f} "
          f"| edge {profit_pct:.1%} | budget ${arb_budget:.2f} "
          f"| exp profit ${arb_budget * profit_pct:.3f}")

    loop = asyncio.get_running_loop()

    def _make_order(token_id, side, amount):
        return TradeOrder(
            market_question=question,
            condition_id=condition_id,
            token_id=token_id,
            side=side,
            amount_usdc=amount,
            market_prob=yes_ask if side == "YES" else no_ask,
            estimated_prob=1.0,
            kelly_fraction=1.0,
            mode=mode,
            tag=tag,
            secs_left=0.0,
        )

    yes_order = _make_order(token_id_yes, "YES", yes_usdc)
    no_order  = _make_order(token_id_no,  "NO",  no_usdc)

    # Place both legs simultaneously to minimise leg risk
    res_yes, res_no = await asyncio.gather(
        loop.run_in_executor(None, execute, yes_order),
        loop.run_in_executor(None, execute, no_order),
    )

    if res_yes.success and res_no.success:
        _arb_cooldown[condition_id] = now
        risk.record(arb_budget)
        print(f"  [{tag}] Both legs placed — locked +${arb_budget * profit_pct:.3f}")
        _log_decision(tag, question, "ARB",
                      f"YES@{yes_ask:.2f}+NO@{no_ask:.2f}={sum_price:.2f} edge={profit_pct:.1%}",
                      profit_pct, sum_price, 1.0)
        return True
    elif res_yes.success and not res_no.success:
        print(f"  [{tag}] !! PARTIAL ARB — YES filled, NO FAILED: {res_no.message[:80]}")
        print(f"  [{tag}] !! Unhedged YES position — monitor manually!")
        _log_decision(tag, question, "ARB_PARTIAL", f"NO leg failed: {res_no.message[:60]}")
        return False
    else:
        print(f"  [{tag}] ARB failed: YES={res_yes.message[:60]}")
        return False


# ── 5-Min signal handler ──────────────────────────────────────────────────────


async def handle_5min_signal(signal: Signal, risk: RiskManager, stats: StatsTracker,
                             btc5m=None) -> bool:
    tag = "BTC5M-STRAT"

    ok, reason = risk.can_trade()
    if not ok:
        print(f"  [{tag}] Skip: {reason}")
        _log_decision(tag, signal.market_question, "SKIP", f"Risk: {reason}",
                      signal.gap, signal.market_prob, signal.estimated_prob)
        return False

    MIN_BET  = float(os.getenv("MIN_BET_USDC", "1.0"))
    bet_usdc = float(os.getenv("FIXED_BET_USDC", str(MIN_BET)))
    if risk.available_capital() < bet_usdc:
        print(f"  [{tag}] Skip: insufficient capital ${risk.available_capital():.2f} < ${bet_usdc:.2f}")
        _log_decision(tag, signal.market_question, "SKIP", f"Capital ${risk.available_capital():.2f} < bet ${bet_usdc:.2f}",
                      signal.gap, signal.market_prob, signal.estimated_prob)
        return False

    # ── Regla de riesgo 1: corte de tiempo — va PRIMERO, antes de cualquier I/O ──
    _MIN_SECS_TO_TRADE = int(os.getenv("5MIN_MIN_SECS_TO_TRADE", "30"))
    _secs_left = float(signal.metadata.get("secs_left", 999.0))
    if _secs_left <= _MIN_SECS_TO_TRADE:
        print(f"  [{tag}] ABORT — {_secs_left:.0f}s to close <= min {_MIN_SECS_TO_TRADE}s. Trade cancelled.")
        _log_decision(tag, signal.market_question, "SKIP",
                      f"Insufficient time: {_secs_left:.0f}s <= {_MIN_SECS_TO_TRADE}s to close",
                      signal.gap, signal.market_prob, signal.estimated_prob)
        return False

    _loop = asyncio.get_running_loop()

    # Use CLOB OB best ask as the real token price — Gamma API can lag by 30-60s.
    _h_secs_left = signal.metadata.get("secs_left", 0)
    _h_in_early  = (_EARLY_MAX_SECS_GD > 0
                    and _h_secs_left > _NORMAL_MAX_SECS_GD
                    and _h_secs_left <= _EARLY_MAX_SECS_GD)
    if _h_in_early:
        MIN_TOKEN = float(os.getenv("5MIN_EARLY_MIN_TOKEN", "0.30"))
        MAX_TOKEN = float(os.getenv("5MIN_EARLY_MAX_TOKEN", "0.70"))
    else:
        MIN_TOKEN = float(os.getenv("5MIN_MIN_TOKEN_PRICE", "0.40"))
        MAX_TOKEN = float(os.getenv("5MIN_MAX_TOKEN_PRICE", "0.70"))
    yes_prob   = signal.market_prob
    clob_price = None
    if signal.token_id and os.getenv("LIVE_TRADING", "false").lower() == "true":
        clob_price = await _loop.run_in_executor(
            None, check_slippage, signal.token_id, signal.direction, bet_usdc
        )
    if clob_price is not None:
        token_price = clob_price
        if token_price < MIN_TOKEN or token_price > MAX_TOKEN:
            label = "CLOB_CHEAP" if token_price < MIN_TOKEN else "CLOB_EXPENSIVE"
            print(f"  [{tag}] Skip: {label} CLOB={token_price:.2f} outside [{MIN_TOKEN:.2f}-{MAX_TOKEN:.2f}]")
            _log_decision(tag, signal.market_question, "SKIP", f"{label}({token_price:.2f})",
                          signal.gap, signal.market_prob, signal.estimated_prob)
            # Price may recover next tick — discard so bot re-checks CLOB on next evaluation
            if btc5m is not None:
                btc5m._open_entry_done.discard(signal.condition_id)
            return False
        actual_market_prob = clob_price if signal.direction == "YES" else 1.0 - clob_price
    else:
        actual_market_prob = yes_prob
        token_price = yes_prob if signal.direction == "YES" else max(0.01, 1.0 - yes_prob)

    order = TradeOrder(
        market_question=signal.market_question,
        condition_id=signal.condition_id,
        token_id=signal.token_id,
        side=signal.direction,
        amount_usdc=bet_usdc,
        market_prob=actual_market_prob,
        estimated_prob=signal.estimated_prob,
        kelly_fraction=1.0,
        mode="LIVE" if os.getenv("LIVE_TRADING", "false").lower() == "true" else "PAPER",
        tag="BTC5M-STRAT",
        secs_left=signal.metadata.get("secs_left", 0.0),
    )
    # Retry once on transient network errors — asyncio.sleep no bloquea el event loop
    result = await _loop.run_in_executor(None, execute, order)
    if not result.success and "status_code=None" in result.message:
        await asyncio.sleep(2)
        result = await _loop.run_in_executor(None, execute, order)

    ts  = datetime.now().strftime("%H:%M:%S")
    mkt = signal.market_question[signal.market_question.find("May"):signal.market_question.find("May")+25] if "May" in signal.market_question else signal.market_question[:25]
    print(f"\r{' '*120}\r"
          f"[{ts}] BTC5M >> {signal.direction} ${bet_usdc:.2f} | "
          f"gap {signal.gap:+.1%} | {mkt} | "
          f"{signal.metadata.get('secs_left',0):.0f}s | "
          f"BTC ${signal.metadata.get('btc_price',0):,.0f}")

    if result.success:
        if btc5m is not None:
            btc5m._last_trade_ts[signal.condition_id] = datetime.now(timezone.utc).timestamp()
            btc5m._last_trade_dir[signal.condition_id] = signal.direction
            # Always mark position open — tp_order_id empty means TP failed, still block re-entry
            btc5m._open_tp_orders[signal.condition_id] = result.tp_order_id or "NO_TP"
    else:
        # Only retry if executor rejected on price (MAX_ENTRY_PRICE, token band).
        # Do NOT discard for spread/size/network errors — those won't self-correct.
        # Only retry if executor rejected on max price — token band rejections won't self-correct
        _retry_keywords = ("MAX_ENTRY_PRICE", "entry price")
        if btc5m is not None and any(k.lower() in result.message.lower() for k in _retry_keywords):
            btc5m._open_entry_done.discard(signal.condition_id)
        btc_target = signal.metadata.get("price_to_beat", 0.0)
        record_buy(
            token_id=signal.token_id,
            market_question=signal.market_question,
            side=signal.direction,
            amount_usdc=bet_usdc,
            buy_price=token_price,
            condition_id=signal.condition_id,
            tag="BTC5M-STRAT",
            btc_price_entry=signal.metadata.get("btc_price", 0.0),
            btc_target=btc_target,
            gap=signal.gap,
            tp_order_id=result.tp_order_id,
            end_ts=float(signal.metadata.get("end_ts", 0.0)),
        )
        risk.record(bet_usdc)
        stats.record_trade(signal, bet_usdc, signal.direction)
    action = "TRADE" if result.success else "TRADE_FAILED"
    _log_decision(tag, signal.market_question, action, f"{signal.direction} ${bet_usdc:.2f}",
                  signal.gap, signal.market_prob, signal.estimated_prob,
                  {"secs_left": signal.metadata.get("secs_left"), "bet": round(bet_usdc, 2)})
    if not result.success:
        _log_error(tag, result.message, f"{signal.direction} {signal.market_question[:60]}")
    return result.success


# ── Strategy runners ──────────────────────────────────────────────────────────

async def run_crypto(strategy: CryptoStrategy, risk: RiskManager,
                     stats: StatsTracker, news: NewsAutomation):
    tag = strategy._tag
    reconnect_delay = 5

    while True:  # outer reconnect loop
        if not _strategy_enabled(tag):
            stats.strategy_status[tag] = f"[{tag}] disabled"
            await asyncio.sleep(15)
            continue
        try:
            await strategy.connect()
            print(f"\r{' '*120}\r[{tag}] Binance WebSocket connected ({strategy.symbol}). Scanning markets...")
            reconnect_delay = 5  # reset on successful connect
            _no_tick_streak = 0
            _connect_ts     = datetime.now(timezone.utc).timestamp()

            while True:
                if not _strategy_enabled(tag):
                    stats.strategy_status[tag] = f"[{tag}] disabled"
                    await strategy.disconnect()
                    break
                # Hourly restart: prevents stale connections and filter drift
                if datetime.now(timezone.utc).timestamp() - _connect_ts >= 3600:
                    print(f"\r{' '*120}\r[{tag}] Hourly restart — refreshing WebSocket connection")
                    await strategy.disconnect()
                    break
                signal = await strategy.calculate_signal()
                # Stale WebSocket guard: force reconnect after 30s with no price data
                _prices = getattr(strategy, "_prices", None)
                if not _prices:
                    _no_tick_streak += 1
                    if _no_tick_streak >= 6:
                        raise RuntimeError(f"No tick for {_no_tick_streak * 5}s — stale WS, reconnecting")
                else:
                    _no_tick_streak = 0

                stats.strategy_status[tag] = strategy.status_line()
                stats.prob_snapshot[tag]   = strategy.current_probs()

                if signal and signal.is_tradeable():
                    handle_signal(signal, risk, stats)
                else:
                    ts = datetime.now().strftime("%H:%M:%S")
                    if strategy.asset_name == "BTC":
                        print(f"[{ts}] {strategy.status_line()}   ", end="\r")

                if stats.should_print():
                    stats.print_panel(news.status(), risk.committed_usdc)
                else:
                    # Keep status.json fresh for dashboard (max 1 write per 5s)
                    now = datetime.now(timezone.utc).timestamp()
                    if now - stats._last_status_write >= 5:
                        stats._write_status_json(news.status(), risk.committed_usdc)
                        stats._last_status_write = now

        except Exception as e:
            await strategy.disconnect()
            reconnect_delay = min(reconnect_delay * 2, 60)  # backoff up to 60s
            print(f"\r{' '*120}\r[{tag}] Disconnected: {e}")
            print(f"\r{' '*120}\r[{tag}] Reconnecting in {reconnect_delay}s...")
            _log_error(tag, e, "WebSocket disconnected")
            stats.strategy_status[tag] = f"[{tag}] offline — retry in {reconnect_delay}s..."
            await asyncio.sleep(reconnect_delay)


async def run_macro(strategy: MacroStrategy, risk: RiskManager,
                    stats: StatsTracker, news: NewsAutomation):
    tag = strategy._tag
    print(f"[{tag}] Macro strategy ready — listening for FED/CPI/unemployment/GDP news...")
    while True:
        if not _strategy_enabled(tag):
            stats.strategy_status[tag] = f"[{tag}] disabled"
            await asyncio.sleep(15)
            continue
        try:
            signal = await strategy.calculate_signal()
            stats.strategy_status[tag] = strategy.status_line()
            if signal and signal.is_tradeable():
                handle_signal(signal, risk, stats)
        except Exception as e:
            print(f"\r{' '*120}\r[{tag} ERROR] {e}")
            _log_error(tag, e, "macro signal")
        await asyncio.sleep(5)


async def run_sports(strategy: SportsStrategy, risk: RiskManager,
                     stats: StatsTracker, news: NewsAutomation):
    print("[SPORTS-STRAT] Sports strategy ready. Waiting for match data...")
    while True:
        try:
            signal = await strategy.calculate_signal()
            stats.strategy_status["SPORTS-STRAT"] = (
                "[SPORTS-STRAT] waiting for match data..."
                if not signal else f"[SPORTS-STRAT] signal: {signal.market_question[:40]}"
            )
            if signal and signal.is_tradeable():
                handle_signal(signal, risk, stats)
        except Exception as e:
            print(f"\r{' '*120}\r[SPORTS ERROR] {e}")
            _log_error("SPORTS-STRAT", e, "sports signal")
        await asyncio.sleep(30)


async def run_5min(strategy: BTC5MinStrategy, risk: RiskManager,
                   stats: StatsTracker, news: NewsAutomation):
    tag = "BTC5M-STRAT"
    reconnect_delay = 5
    while True:
        if not _strategy_enabled(tag):
            stats.strategy_status[tag] = f"[{tag}] disabled"
            await asyncio.sleep(15)
            continue
        try:
            await strategy.connect()
            reconnect_delay = 5
            _last_skip_log: dict[str, float] = {}
            _no_cl_streak  = 0   # consecutive polls with stale Chainlink cache
            _connect_ts    = datetime.now(timezone.utc).timestamp()
            while True:
                if not _strategy_enabled(tag):
                    stats.strategy_status[tag] = f"[{tag}] disabled"
                    await strategy.disconnect()
                    break
                # Hourly restart: refresh state accumulation
                if datetime.now(timezone.utc).timestamp() - _connect_ts >= 3600:
                    print(f"\r{' '*120}\r[{tag}] Hourly restart — refreshing Chainlink polling session")
                    await strategy.disconnect()
                    break
                signal = await strategy.calculate_signal()
                # Chainlink staleness guard: if oracle cache >60s old, something is wrong
                if strategy._latest_price() == 0.0:
                    _no_cl_streak += 1
                    if _no_cl_streak >= 60:
                        raise RuntimeError(f"Chainlink cache stale for {_no_cl_streak // 2}s — restarting")
                else:
                    _no_cl_streak = 0
                stats.strategy_status[tag] = strategy.status_line()
                # Arb check: runs every poll cycle, independent of directional signal
                if strategy._current_market:
                    await handle_arb_trade(strategy, risk, stats)
                if signal:
                    _sig_secs = signal.metadata.get("secs_left", 0)
                    _in_early = (_EARLY_MAX_SECS_GD > 0
                                 and _sig_secs > _NORMAL_MAX_SECS_GD
                                 and _sig_secs <= _EARLY_MAX_SECS_GD)
                    _gap_thresh = _EARLY_MIN_GAP if _in_early else _MIN_GAP_THRESHOLD
                if signal and signal.is_tradeable(threshold=_gap_thresh):
                    await handle_5min_signal(signal, risk, stats, btc5m=strategy)
                elif signal:
                    # Log SKIP at most once per 30s per market window (deduplicate tick spam)
                    _now = datetime.now(timezone.utc).timestamp()
                    _cid = signal.condition_id or signal.market_question[:40]
                    if _now - _last_skip_log.get(_cid, 0) >= 30:
                        _last_skip_log[_cid] = _now
                        _log_decision(tag, signal.market_question, "SKIP",
                                      f"Gap {signal.gap:+.1%} below min {_gap_thresh:.0%}",
                                      signal.gap, signal.market_prob, signal.estimated_prob)
                now = datetime.now(timezone.utc).timestamp()
                if now - stats._last_status_write >= 5:
                    stats._write_status_json(news.status(), risk.committed_usdc)
                    stats._last_status_write = now
        except Exception as e:
            await strategy.disconnect()
            reconnect_delay = min(reconnect_delay * 2, 60)
            err_str = str(e)[:120]
            # Classify error to show meaningful state in dashboard instead of "Bot offline"
            if any(k in err_str.lower() for k in ("429", "too many", "rate")):
                status_label = f"[{tag}] API_SATURADA — retry {reconnect_delay}s"
            elif any(k in err_str.lower() for k in ("connect", "timeout", "network", "incomplete")):
                status_label = f"[{tag}] RECONECTANDO ({reconnect_delay}s)..."
            else:
                status_label = f"[{tag}] offline — retry {reconnect_delay}s"
            print(f"\r{' '*120}\r[{tag}] {err_str}")
            print(f"\r{' '*120}\r[{tag}] Reconnecting in {reconnect_delay}s...")
            _log_error(tag, e, "WebSocket disconnected")
            stats.strategy_status[tag] = status_label
            # Heartbeat: keep status.json alive during reconnect so dashboard shows state
            try:
                stats._write_status_json(news.status(), risk.committed_usdc)
            except Exception:
                pass
            # Write live_state NO_MARKET so BTC5Min card shows reconnect state
            try:
                import live_state as _ls
                _ls.push({"state": status_label, "timestamp": datetime.now(timezone.utc).isoformat()})
            except Exception:
                pass
            await asyncio.sleep(reconnect_delay)


async def run_daily_reset(risk: RiskManager, stats: StatsTracker):
    """Fires at UTC midnight: generates daily report, then resets daily counters."""
    last_date = _et_today()
    while True:
        await asyncio.sleep(60)
        today = _et_today()
        if today == last_date:
            continue
        date_str  = last_date   # yesterday — capture BEFORE updating last_date
        last_date = today
        print(f"\n[SYSTEM] ET midnight — generating daily report...")
        try:
            from daily_report import generate_daily_report
            generate_daily_report()
        except Exception as e:
            print(f"  [DAILY REPORT ERROR] {e}")
        # Save daily P&L snapshot to history before reset
        try:
            pnl_path = os.path.join("logs", "pnl_5min.json")
            resolved_path = os.path.join("logs", "resolved_trades.jsonl")
            snap = {"date": date_str, "bankroll_end": round(risk.bankroll, 2),
                    "btc5m": {}, "all_strats": {}}
            # BTC5M stats from pnl_5min.json
            if os.path.exists(pnl_path):
                with open(pnl_path, encoding="utf-8") as _f:
                    pdata = json.load(_f)
                if pdata.get("date") == date_str:
                    trades = pdata.get("trades", [])
                    wins   = sum(1 for t in trades if t.get("win"))
                    losses = sum(1 for t in trades if not t.get("win"))
                    snap["btc5m"] = {
                        "trades": len(trades), "wins": wins, "losses": losses,
                        "win_rate": round(wins / len(trades), 4) if trades else 0,
                        "pnl": round(sum(t.get("pnl", 0) for t in trades), 2),
                    }
            # All strategies from resolved_trades.jsonl (today only)
            if os.path.exists(resolved_path):
                with open(resolved_path, encoding="utf-8") as _f:
                    all_res = [json.loads(l) for l in _f if l.strip()]
                today_res = [r for r in all_res if r.get("date") == date_str]
                if today_res:
                    wins = sum(1 for r in today_res if r.get("win"))
                    snap["all_strats"] = {
                        "trades": len(today_res), "wins": wins,
                        "losses": len(today_res) - wins,
                        "pnl": round(sum(r.get("pnl", 0) for r in today_res), 2),
                    }
            hist_path = os.path.join("logs", "daily_history.jsonl")
            with open(hist_path, "a", encoding="utf-8") as _f:
                _f.write(json.dumps(snap) + "\n")
            print(f"  [DAILY] Snapshot saved: {date_str} | BTC5M PNL={snap['btc5m'].get('pnl','?')}")
        except Exception as e:
            print(f"  [DAILY SNAPSHOT ERROR] {e}")
        try:
            from resolution_monitor import scan_traded_markets
            scan_traded_markets()
        except Exception as e:
            print(f"  [RESOLUTION MONITOR ERROR] {e}")
        # Reconcile with positions.json so risk limits reflect actual exposure
        open_pos  = load_positions()
        open_usdc = sum(p.get("usdc", 0.0) for p in open_pos)
        risk.reset_daily(open_positions_count=len(open_pos), open_positions_usdc=open_usdc)
        stats.reset_daily(new_bankroll=risk.bankroll)
        print(f"[SYSTEM] Daily reset | bankroll: ${risk.bankroll:.2f} | "
              f"carrying {len(open_pos)} open position(s) (${open_usdc:.2f} committed)")


async def run_position_manager(risk: RiskManager, stats: StatsTracker,
                               btc5m: "BTC5MinStrategy | None" = None):
    print("[SYSTEM] Position manager (TP/SL) started...")
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, backfill_position_targets)
    _backfill_tick = 0
    while True:
        try:
            closed = await loop.run_in_executor(None, scan_positions)
            # Re-run backfill every ~2 min so new positions get their priceToBeat
            _backfill_tick += 1
            if _backfill_tick % 8 == 0:   # 8 × 15s = 120s
                import threading
                threading.Thread(target=backfill_position_targets, daemon=True).start()
            for close in closed:
                usdc_committed = close.get("usdc_committed", 0.0)
                pnl_usdc       = close.get("pnl_usdc", 0.0)
                risk.release(usdc_committed, pnl_usdc)
                stats.bankroll = risk.bankroll
                pnl_sign  = f"+${pnl_usdc:.2f}" if pnl_usdc >= 0 else f"-${abs(pnl_usdc):.2f}"
                result    = "WIN " if pnl_usdc > 0 else "LOSS"
                tag_c     = close.get("tag", "?").replace("-STRAT","")
                mkt_short = close.get("market","")[-25:]
                ts_now    = datetime.now().strftime("%H:%M:%S")
                print(f"\r{' '*120}\r"
                      f"[{ts_now}] {tag_c} << {result} {pnl_sign} | "
                      f"bankroll ${risk.bankroll:.2f} | {mkt_short}")
                # Persist resolution for all strategies (dashboard history)
                try:
                    import json as _json
                    os.makedirs("logs", exist_ok=True)
                    rec = {
                        "time":         datetime.now().strftime("%H:%M:%S"),
                        "date":         _et_today(),
                        "tag":          close.get("tag", ""),
                        "market":       close.get("market", "")[:60],
                        "side":         close.get("side", ""),
                        "bet":          round(usdc_committed, 2),
                        "pnl":          round(pnl_usdc, 2),
                        "win":          pnl_usdc > 0,
                        "gap":          round(close.get("gap", 0.0), 4),
                        "reason":       close.get("reason", ""),
                        "condition_id": close.get("condition_id", ""),
                    }
                    with open(os.path.join("logs", "resolved_trades.jsonl"), "a", encoding="utf-8") as _f:
                        _f.write(_json.dumps(rec) + "\n")
                except Exception:
                    pass
                if btc5m and close.get("tag") == "BTC5M-STRAT":
                    btc5m.record_result(
                        bet_usdc=usdc_committed,
                        pnl_usdc=pnl_usdc,
                        market_q=close.get("market", ""),
                        side=close.get("side", ""),
                        gap=close.get("gap", 0.0),
                        btc_entry=close.get("btc_price_entry", 0.0),
                        btc_exit=btc5m._latest_price(),
                        btc_target=close.get("btc_target", 0.0),
                        reason=close.get("reason", ""),
                    )
        except Exception as e:
            print(f"  [POSITION MANAGER ERROR] {e}")
            _log_error("POSITION-MGR", e, "scan_positions")
        await asyncio.sleep(5)


async def run_balance_sync(risk: RiskManager, stats: StatsTracker, interval_sec: int = 300):
    """Sync risk.bankroll with real CLOB balance every 5 minutes."""
    await asyncio.sleep(60)  # wait 1 min after startup before first sync
    while True:
        try:
            from executor import _get_clob_client
            from py_clob_client_v2.clob_types import BalanceAllowanceParams
            client = _get_clob_client()
            if client and not risk.committed_usdc > 0:  # skip sync while positions open
                bal = client.get_balance_allowance(BalanceAllowanceParams(asset_type="COLLATERAL"))
                clob_balance = int(bal["balance"]) / 1e6
                if abs(clob_balance - risk.bankroll) > 0.05:  # only update if drift > 5¢
                    print(f"[BALANCE SYNC] CLOB ${clob_balance:.4f} vs internal ${risk.bankroll:.4f} → updating")
                    risk.bankroll = clob_balance
                    stats.bankroll = clob_balance
                    risk._save_bankroll()
        except Exception as _e:
            pass
        await asyncio.sleep(interval_sec)


# ── Market selections config ──────────────────────────────────────────────────

_MARKET_SELECTIONS_FILE = os.path.join("logs", "market_selections.json")
_DEFAULT_MACRO_TYPES    = {"fed", "cpi", "unemployment", "gdp"}


def _load_market_selections() -> dict:
    """Read market_selections.json written by the dashboard Markets page."""
    try:
        with open(_MARKET_SELECTIONS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _apply_market_selections(sports_strategy: "SportsStrategy") -> tuple[set[str], bool]:
    """
    Read market_selections.json and populate macro types + sports watchlist.
    Returns (macro_enabled_types, sports_active).
    Called at bot startup so dashboard selections take effect immediately.
    """
    sel = _load_market_selections()

    # Macro types — default = all
    raw_types   = sel.get("macro_enabled_types", list(_DEFAULT_MACRO_TYPES))
    macro_types = set(raw_types) if raw_types else _DEFAULT_MACRO_TYPES

    # Sports watched markets
    sports_entries = sel.get("sports_watched", [])
    for entry in sports_entries:
        home = entry.get("home_team", "Team A")
        away = entry.get("away_team", "Team B")
        kick = entry.get("kickoff_utc", "")
        sports_strategy.watch_market(home, away, kickoff_utc=kick)
    sports_active = bool(sports_entries)

    # Log selections
    print(f"[MARKETS] Macro types: {', '.join(sorted(macro_types)).upper()}")
    if sports_active:
        print(f"[MARKETS] Sports watching: {len(sports_entries)} match(es)")
    else:
        print("[MARKETS] Sports: no markets selected (configure via dashboard /markets tab)")

    return macro_types, sports_active


# ── Live-state SSE mini-server (port 5001) ────────────────────────────────────
# Serves in-memory state from live_state.py to dashboard.py via SSE.
# Runs in a daemon thread — no asyncio, no disk I/O.

def _start_live_sse_server():
    import threading as _th
    try:
        from flask import Flask as _Flask, Response as _Response
        import live_state as _ls, json as _json

        _app = _Flask("live_state_sse")
        _app.logger.disabled = True
        import logging as _log
        _log.getLogger("werkzeug").setLevel(_log.ERROR)

        @_app.route("/stream")
        def _stream():
            def _gen():
                ver = 0
                while True:
                    new_ver = _ls.wait_for_update(ver, timeout=1.0)
                    if new_ver != ver:
                        ver = new_ver
                        yield f"data: {_json.dumps(_ls.snapshot())}\n\n"
                    else:
                        yield ": heartbeat\n\n"   # keep connection alive
            return _Response(
                _gen(), mimetype="text/event-stream",
                headers={"Cache-Control": "no-cache",
                         "X-Accel-Buffering": "no",
                         "Access-Control-Allow-Origin": "*"},
            )

        @_app.route("/snapshot")
        def _snap():
            from flask import jsonify as _j
            return _j(_ls.snapshot())

        _app.run(host="127.0.0.1", port=5001, threaded=True, use_reloader=False)
    except Exception as _e:
        print(f"[LIVE-SSE] Mini-server failed to start: {_e}")

import threading as _thr_module
_thr_module.Thread(target=_start_live_sse_server, daemon=True).start()


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    # Sync real CLOB balance on startup
    _real_bankroll = BANKROLL_USDC
    try:
        from executor import _get_clob_client
        from py_clob_client_v2.clob_types import BalanceAllowanceParams
        _client = _get_clob_client()
        if _client:
            _bal = _client.get_balance_allowance(BalanceAllowanceParams(asset_type="COLLATERAL"))
            _real_bankroll = int(_bal["balance"]) / 1e6
            print(f"[INIT] CLOB balance: ${_real_bankroll:.4f} USDC (overrides .env BANKROLL_USDC={BANKROLL_USDC})")
    except Exception as _e:
        print(f"[INIT] Balance fetch failed, using .env value ${BANKROLL_USDC}: {_e}")

    risk  = RiskManager.from_disk(_real_bankroll)
    # If CLOB balance differs significantly from disk, trust CLOB (deposit/withdrawal happened)
    if abs(_real_bankroll - risk.bankroll) > 0.50:
        print(f"[INIT] Bankroll mismatch: disk=${risk.bankroll:.2f} vs CLOB=${_real_bankroll:.2f} → using CLOB")
        risk.bankroll = _real_bankroll
        risk._save_bankroll()
    stats = StatsTracker.from_disk(bankroll=risk.bankroll)

    # ── Load market selections from dashboard config ─────────────────────────
    sports        = SportsStrategy()
    macro_types, sports_active = _apply_market_selections(sports)

    # Crypto strategies — one WebSocket per asset
    btc = CryptoStrategy("BTCUSDT", "BTC", ["bitcoin", "btc"])
    eth = CryptoStrategy("ETHUSDT", "ETH", ["ethereum", "eth"])
    sol = CryptoStrategy("SOLUSDT", "SOL", ["solana", "sol"])
    xrp = XRPStrategy()

    macro = MacroStrategy(enabled_types=macro_types)
    btc5m = BTC5MinStrategy(bankroll=risk.bankroll)  # use real bankroll from disk

    news = NewsAutomation()
    strategies_for_news = [btc, eth, sol, xrp, macro]
    if sports_active:
        strategies_for_news.append(sports)
    for s in strategies_for_news:
        news.register(s)
        if hasattr(s, "set_news_monitor"):
            s.set_news_monitor(news)
    news.start_monitoring(interval=NEWS_INTERVAL)

    # Pre-populate status so all strategies appear in the very first stats panel
    # even before their WebSocket connects or first tick arrives.
    stats.strategy_status["BTC-STRAT"]    = "[BTC-STRAT]   connecting..."
    stats.strategy_status["ETH-STRAT"]    = "[ETH-STRAT]   connecting..."
    stats.strategy_status["SOL-STRAT"]    = "[SOL-STRAT]   connecting..."
    stats.strategy_status["XRP-STRAT"]    = "[XRP-STRAT]   connecting..."
    stats.strategy_status["MACRO-STRAT"]  = f"[MACRO-STRAT] watching: {'/'.join(sorted(macro_types)).upper()} | waiting for news..."
    stats.strategy_status["BTC5M-STRAT"]  = "[BTC5M-STRAT] connecting..."
    if sports_active:
        n_watched = len(sports._watched)
        stats.strategy_status["SPORTS-STRAT"] = f"[SPORTS-STRAT] watching {n_watched} match(es) — waiting for news..."
    else:
        stats.strategy_status["SPORTS-STRAT"] = "[SPORTS-STRAT] disabled (no markets selected)"

    # Write initial status.json immediately so dashboard shows "live" on startup
    stats._write_status_json(news.status(), 0.0)

    # Record session start
    _sess_ts    = datetime.now(timezone.utc).isoformat()
    _sess_start = risk.bankroll
    try:
        os.makedirs("logs", exist_ok=True)
        with open(os.path.join("logs", "session_history.jsonl"), "a", encoding="utf-8") as _f:
            _f.write(json.dumps({"event": "start", "ts": _sess_ts,
                                  "bankroll": round(_sess_start, 2)}) + "\n")
    except Exception:
        pass

    os.system("cls")
    stats.print_panel(news.status(), 0.0)

    runners = [
        run_crypto(btc,   risk, stats, news),
        run_crypto(eth,   risk, stats, news),
        run_crypto(sol,   risk, stats, news),
        run_crypto(xrp,   risk, stats, news),
        run_macro(macro,  risk, stats, news),
        run_5min(btc5m,   risk, stats, news),
        run_position_manager(risk, stats, btc5m),
        run_daily_reset(risk, stats),
        run_balance_sync(risk, stats),
    ]
    if sports_active:
        runners.append(run_sports(sports, risk, stats, news))

    try:
        await asyncio.gather(*runners)
    finally:
        _save_session_end(_sess_ts, _sess_start, risk.bankroll, btc5m)


def _save_session_end(start_ts: str, start_bankroll: float, end_bankroll: float, btc5m):
    """Write session summary to session_history.jsonl on shutdown."""
    try:
        summary = btc5m._pnl_summary() if btc5m else {}
        rec = {
            "event":           "end",
            "ts_start":        start_ts,
            "ts_end":          datetime.now(timezone.utc).isoformat(),
            "bankroll_start":  round(start_bankroll, 2),
            "bankroll_end":    round(end_bankroll, 2),
            "pnl":             round(end_bankroll - start_bankroll, 2),
            "trades":          summary.get("resolved", 0),
            "wins":            summary.get("wins", 0),
            "losses":          summary.get("losses", 0),
            "win_rate":        summary.get("win_rate", 0),
        }
        with open(os.path.join("logs", "session_history.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nBot stopped.")

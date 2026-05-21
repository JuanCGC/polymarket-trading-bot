"""
In-memory live state for real-time dashboard streaming.
Updated by the bot on every signal tick; served via SSE from the bot process.
Zero disk I/O in the hot path.
"""
import threading
import time

_state: dict = {
    "btc_price":        0.0,
    "momentum_30s":     0.0,
    "state":            "STARTING",
    "poly_prob":        0.5,
    "implied_prob":     0.5,
    "gap":              0.0,
    "ob_imbalance":      0.0,
    "poly_ob_imbalance": 0.0,
    "poly_ob_wall":      False,
    "candle_signal":    0.0,
    "chainlink_live":   0.0,
    "oracle_updated":   False,
    "chainlink_signal": 0.0,
    "current_market":   None,
    "market_end_ts":    None,
    "seconds_remaining": 0,
    "daily_loss_pct":   0.0,
    "trades_today":     0,
    "pnl_summary":      {},
    "consec_losses":    0,
    "timestamp":        "",
}
_lock    = threading.Lock()
_version = 0          # increments on every push()


def push(patch: dict) -> None:
    """Update state dict atomically. Called from asyncio event loop — lock is brief."""
    global _version
    with _lock:
        _state.update(patch)
        _version += 1


def snapshot() -> dict:
    """Shallow copy of current state. Thread-safe."""
    with _lock:
        return dict(_state)


def wait_for_update(last_version: int, timeout: float = 1.0) -> int:
    """
    Block until version > last_version or timeout.
    Polls at 40ms → max latency ≈ 40ms after a push().
    Returns current version (may equal last_version on timeout).
    """
    deadline = time.monotonic() + timeout
    while True:
        with _lock:
            v = _version
        if v > last_version:
            return v
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return last_version
        time.sleep(min(0.04, remaining))

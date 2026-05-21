"""
Fetch historical Chainlink BTC/USD prices from Polygon via raw JSON-RPC.
No web3 required — uses eth_abi + requests.

Chainlink BTC/USD aggregator on Polygon Mainnet:
  0xc907E116054Ad103354f2D350FD2514433D57F6f
"""
import struct
import requests
from eth_abi import decode

POLYGON_RPCS  = [
    "https://polygon.drpc.org",
    "https://polygon-bor-rpc.publicnode.com",
]
AGGREGATOR    = "0xc907E116054Ad103354f2D350FD2514433D57F6f"
DECIMALS      = 8          # BTC/USD feed uses 8 decimals
PHASE_OFFSET  = 64         # roundId = phaseId << 64 | aggregatorRoundId

# Function selectors
SEL_LATEST    = "feaf968c"   # latestRoundData()
SEL_GET_ROUND = "9a6fc8f5"   # getRoundData(uint80)


def _rpc_call(data: str) -> str | None:
    """eth_call to Chainlink aggregator with RPC fallback. Returns raw hex or None."""
    payload = {
        "jsonrpc": "2.0", "method": "eth_call", "id": 1,
        "params": [{"to": AGGREGATOR, "data": f"0x{data}"}, "latest"],
    }
    for rpc in POLYGON_RPCS:
        try:
            r      = requests.post(rpc, json=payload, timeout=6)
            result = r.json().get("result", "")
            if result and result != "0x":
                return result
        except Exception:
            continue
    return None


def _decode_round(hex_result: str) -> tuple[int, float, int, int] | None:
    """Decode getRoundData/latestRoundData response → (roundId, price_usd, startedAt, updatedAt)."""
    try:
        raw = bytes.fromhex(hex_result[2:])
        roundId, answer, startedAt, updatedAt, _ = decode(
            ["uint80", "int256", "uint256", "uint256", "uint80"], raw
        )
        return int(roundId), int(answer) / 10**DECIMALS, int(startedAt), int(updatedAt)
    except Exception:
        return None


def _get_latest() -> tuple[int, float, int, int] | None:
    result = _rpc_call(SEL_LATEST)
    return _decode_round(result) if result else None


def _get_round(round_id: int) -> tuple[int, float, int, int] | None:
    # Encode uint80 argument (padded to 32 bytes)
    encoded = round_id.to_bytes(32, "big").hex()
    result  = _rpc_call(SEL_GET_ROUND + encoded)
    return _decode_round(result) if result else None


def _extract_phase_and_agg(round_id: int) -> tuple[int, int]:
    phase_id = round_id >> PHASE_OFFSET
    agg_id   = round_id & ((1 << PHASE_OFFSET) - 1)
    return phase_id, agg_id


def get_latest_round() -> tuple[int, float, int] | None:
    """Return (round_id, price_usd, updated_at) for the current Chainlink round."""
    data = _get_latest()
    if data:
        round_id, price, _, updated_at = data
        return round_id, price, updated_at
    return None


def get_btc_price_at(target_ts: int, tolerance_sec: int = 300,
                     strict_before: bool = False) -> float | None:
    """
    Return Chainlink BTC/USD price active at target_ts.

    strict_before=True  → return price from the last round that updated AT OR BEFORE
                          target_ts. Use this for priceToBeat (window-open oracle price).
    strict_before=False → return price from the round with updatedAt CLOSEST to target_ts,
                          considering both sides. Use this for window-close resolution price.

    Returns None if no round found within tolerance_sec.
    """
    latest = _get_latest()
    if not latest:
        return None

    latest_round_id, _, _, _ = latest
    phase_id, latest_agg_id  = _extract_phase_and_agg(latest_round_id)

    # Binary search: find last round where updatedAt <= target_ts
    lo, hi          = 1, latest_agg_id
    before_rid      = None
    before_updated  = None

    while lo <= hi:
        mid  = (lo + hi) // 2
        rid  = (phase_id << PHASE_OFFSET) | mid
        data = _get_round(rid)
        if not data:
            lo = mid + 1
            continue
        _, _, _, updated_at = data
        if updated_at == 0:
            lo = mid + 1
            continue
        if updated_at <= target_ts:
            before_rid     = rid
            before_updated = updated_at
            lo = mid + 1
        else:
            hi = mid - 1

    if strict_before:
        # priceToBeat: must be round active AT window start, never a later round
        if before_rid is None or before_updated is None:
            return None
        if abs(before_updated - target_ts) > tolerance_sec:
            return None
        data = _get_round(before_rid)
        return data[1] if data else None

    # Also fetch the next round (first after target_ts)
    after_rid     = None
    after_updated = None
    if before_rid is not None:
        _, next_agg = _extract_phase_and_agg(before_rid)
        next_rid    = (phase_id << PHASE_OFFSET) | (next_agg + 1)
        next_data   = _get_round(next_rid)
        if next_data:
            _, _, _, upd = next_data
            if upd > 0:
                after_rid     = next_rid
                after_updated = upd

    # Pick the round with updatedAt closest to target_ts
    candidates = []
    if before_rid is not None and before_updated is not None and abs(before_updated - target_ts) <= tolerance_sec:
        candidates.append((abs(before_updated - target_ts), before_rid))
    if after_rid and abs(after_updated - target_ts) <= tolerance_sec:
        candidates.append((abs(after_updated - target_ts), after_rid))

    if not candidates:
        return None

    _, best_rid = min(candidates)
    data = _get_round(best_rid)
    return data[1] if data else None

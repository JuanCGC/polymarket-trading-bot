import json
import os
import time
from datetime import datetime, timezone

import requests

GAMMA_URL = "https://gamma-api.polymarket.com/markets"
BINANCE_URL = "https://api.binance.com/api/v3/klines"
TRADES_PATH = os.path.join(os.path.dirname(__file__), "..", "logs", "trades.jsonl")
FISHY_PATH = os.path.join(os.path.dirname(__file__), "..", "logs", "fishy_resolutions.jsonl")

ASSET_MAP = {
    "bitcoin": "BTCUSDT",
    "btc": "BTCUSDT",
    "ethereum": "ETHUSDT",
    "eth": "ETHUSDT",
    "solana": "SOLUSDT",
    "sol": "SOLUSDT",
    "xrp": "XRPUSDT",
    "ripple": "XRPUSDT",
}

MIN_MAGNITUDE_PCT = 0.001


def detect_symbol(question: str) -> str | None:
    q = question.lower()
    for kw, sym in ASSET_MAP.items():
        if kw in q:
            return sym
    return None


def fetch_gamma_market(condition_id: str) -> dict | None:
    try:
        r = requests.get(f"{GAMMA_URL}/{condition_id}", timeout=15)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def parse_resolution(market: dict) -> float | None:
    try:
        prices = json.loads(market.get("outcomePrices") or "[]")
        if prices:
            return float(prices[0])
    except Exception:
        pass
    return None


def parse_end_ts(market: dict) -> int | None:
    end_date = market.get("endDate") or market.get("end_date_iso")
    if not end_date:
        return None
    try:
        dt = datetime.fromisoformat(end_date.replace("Z", "+00:00"))
        return int(dt.timestamp())
    except Exception:
        return None


def fetch_binance_1h_around(symbol: str, end_ts: int) -> tuple[float | None, float | None]:
    start_ms = (end_ts - 3600) * 1000
    end_ms = end_ts * 1000
    try:
        r = requests.get(
            BINANCE_URL,
            params={"symbol": symbol, "interval": "1h", "startTime": start_ms, "endTime": end_ms, "limit": 2},
            timeout=15,
        )
        r.raise_for_status()
        klines = r.json()
    except Exception:
        return None, None
    if not klines:
        return None, None
    k = klines[-1]
    open_price = float(k[1])
    close_price = float(k[4])
    return open_price, close_price


def check_market_resolution(condition_id: str) -> dict | None:
    market = fetch_gamma_market(condition_id)
    if not market:
        return None

    resolution = parse_resolution(market)
    if resolution is None:
        return None

    end_ts = parse_end_ts(market)
    if not end_ts:
        return None

    question = market.get("question", "")
    symbol = detect_symbol(question)
    if not symbol:
        return None

    open_price, close_price = fetch_binance_1h_around(symbol, end_ts)
    if open_price is None or close_price is None:
        return None
    if open_price == 0:
        return None

    magnitude = abs(close_price - open_price) / open_price
    if magnitude < MIN_MAGNITUDE_PCT:
        return None

    binance_went_up = close_price > open_price
    poly_says_up = resolution >= 0.5

    suspicious = binance_went_up != poly_says_up

    result = {
        "condition_id": condition_id,
        "question": question[:100],
        "symbol": symbol,
        "resolution": resolution,
        "poly_says_up": poly_says_up,
        "binance_open": open_price,
        "binance_close": close_price,
        "binance_went_up": binance_went_up,
        "magnitude_pct": round(magnitude * 100, 4),
        "suspicious": suspicious,
        "end_ts": end_ts,
        "end_date": datetime.fromtimestamp(end_ts, tz=timezone.utc).isoformat(),
    }
    return result


def load_traded_condition_ids() -> list[str]:
    ids = []
    seen = set()
    try:
        with open(TRADES_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    cid = rec.get("order", {}).get("condition_id") or rec.get("condition_id")
                    if cid and cid not in seen:
                        seen.add(cid)
                        ids.append(cid)
                except Exception:
                    pass
    except FileNotFoundError:
        pass
    return ids


def log_fishy(result: dict):
    os.makedirs(os.path.dirname(FISHY_PATH), exist_ok=True)
    with open(FISHY_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(result) + "\n")


def scan_traded_markets():
    condition_ids = load_traded_condition_ids()
    if not condition_ids:
        print("No traded condition_ids found in logs/trades.jsonl")
        return

    print(f"Scanning {len(condition_ids)} unique condition_ids...")
    suspicious_count = 0
    checked = 0
    skipped = 0

    for cid in condition_ids:
        result = check_market_resolution(cid)
        if result is None:
            skipped += 1
            time.sleep(0.15)
            continue

        checked += 1
        flag = " *** SUSPICIOUS ***" if result["suspicious"] else ""
        direction = "UP" if result["binance_went_up"] else "DOWN"
        poly_dir = "UP" if result["poly_says_up"] else "DOWN"
        print(
            f"  {result['symbol']:>8}  poly={poly_dir}({result['resolution']:.2f})  "
            f"binance={direction}({result['magnitude_pct']:.3f}%)  {flag}"
        )
        print(f"    {result['question']}")

        if result["suspicious"]:
            suspicious_count += 1
            log_fishy(result)
            print(f"    [ALERT] Logged to logs/fishy_resolutions.jsonl")

        time.sleep(0.15)

    print(f"\nSummary: {checked} checked | {skipped} skipped (no data) | {suspicious_count} suspicious")
    if suspicious_count:
        print(f"  Suspicious resolutions logged to logs/fishy_resolutions.jsonl")


if __name__ == "__main__":
    scan_traded_markets()

"""Pre-live check: Chainlink API + current BTC5M market."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import requests
from chainlink_prices import get_latest_round

GAMMA    = "https://gamma-api.polymarket.com"
CLOB     = "https://clob.polymarket.com"
BINANCE  = "https://api.binance.com/api/v3"


def check_chainlink():
    print("=== 1. Chainlink API ===")
    result = get_latest_round()
    if not result:
        print("  FAIL — no response from Polygon RPC")
        return False
    round_id, price, updated_at = result
    age = int(time.time()) - updated_at
    print(f"  round_id   : {round_id}")
    print(f"  price      : ${price:,.2f}")
    print(f"  last update: {age}s ago")
    if age > 3600:
        print(f"  WARN — oracle stale ({age}s). Check Polygon RPC.")
    else:
        print("  STATUS     : OK")
    return True


def check_market():
    print("\n=== 2. Current BTC5M Market ===")
    now_ts  = int(time.time())
    slug_ts = (now_ts // 300) * 300
    for offset in range(-1, 4):
        st       = slug_ts + offset * 300
        slug     = f"btc-updown-5m-{st}"
        end_ts   = st + 300
        secs_left = end_ts - now_ts
        if secs_left < 10:
            continue
        try:
            r = requests.get(f"{GAMMA}/events", params={"slug": slug}, timeout=6)
            if not r.ok or not r.json():
                continue
            ev   = r.json()[0]
            mkts = ev.get("markets", [])
            if not mkts:
                continue
            m    = mkts[0]
            meta = ev.get("eventMetadata") or {}
            ptb_raw  = meta.get("priceToBeat", 0)
            ptb      = float(ptb_raw) if ptb_raw else 0.0
            op       = json.loads(m.get("outcomePrices", "[0.5,0.5]"))
            yes_p    = float(op[0])
            clob_ids = json.loads(m.get("clobTokenIds", "[]"))
            token_y  = clob_ids[0] if clob_ids else None
            token_n  = clob_ids[1] if len(clob_ids) > 1 else None

            print(f"  slug       : {slug}")
            print(f"  secs_left  : {secs_left:.0f}s")
            print(f"  yes_price  : {yes_p:.3f}")
            print(f"  price_beat : ${ptb:,.2f}" if ptb else "  price_beat : MISSING")
            print(f"  token_yes  : {token_y[:24]}..." if token_y else "  token_yes  : MISSING")
            print(f"  token_no   : {token_n[:24]}..." if token_n else "  token_no   : MISSING")
            return True, ptb, yes_p
        except Exception as e:
            print(f"  {slug}: {e}")
    print("  STATUS : NO ACTIVE MARKET")
    return False, 0.0, 0.5


def check_binance():
    print("\n=== 3. Binance Feed ===")
    try:
        r = requests.get(f"{BINANCE}/ticker/price", params={"symbol": "BTCUSDT"}, timeout=5)
        if r.ok:
            price = float(r.json()["price"])
            print(f"  BTC/USDT   : ${price:,.2f}")
            print("  STATUS     : OK")
            return price
    except Exception as e:
        print(f"  FAIL — {e}")
    return 0.0


def check_clob(token_id: str):
    print("\n=== 4. Poly CLOB Depth ===")
    if not token_id:
        print("  SKIP — no token_id")
        return
    try:
        r = requests.get(f"{CLOB}/book", params={"token_id": token_id}, timeout=5)
        if not r.ok:
            print(f"  FAIL — HTTP {r.status_code}")
            return
        data    = r.json()
        bids    = data.get("bids", [])
        asks    = data.get("asks", [])
        bid_vol = sum(float(b["size"]) for b in bids)
        ask_vol = sum(float(a["size"]) for a in asks)
        best_bid = max((float(b["price"]) for b in bids), default=0)
        best_ask = min((float(a["price"]) for a in asks), default=1)
        spread   = best_ask - best_bid
        total    = bid_vol + ask_vol
        print(f"  bids       : {len(bids)} levels, {bid_vol:.0f} shares")
        print(f"  asks       : {len(asks)} levels, {ask_vol:.0f} shares")
        print(f"  spread     : {spread:.3f} ({'WIDE >5c' if spread > 0.05 else 'OK'})")
        print(f"  total_depth: {total:.0f} shares ({'LOW <20' if total < 20 else 'OK'})")
        print(f"  best bid/ask: {best_bid:.3f} / {best_ask:.3f}")
    except Exception as e:
        print(f"  FAIL — {e}")


def signal_snapshot(btc: float, ptb: float, yes_p: float, secs_left: float):
    print("\n=== 5. Signal Snapshot ===")
    if btc <= 0 or ptb <= 0:
        print("  SKIP — missing prices")
        return
    delta    = btc - ptb
    delta_pct = delta / ptb * 100
    gap_est  = (yes_p - 0.5) * -1   # rough implied direction
    print(f"  BTC vs strike : ${delta:+,.2f} ({delta_pct:+.3f}%)")
    print(f"  Poly yes_price: {yes_p:.3f}")
    if abs(delta_pct) >= 0.5:
        direction = "UP (YES)" if delta > 0 else "DOWN (NO)"
        print(f"  Oracle likely : {direction} (moved >{0.5}% — Chainlink should update)")
    else:
        print(f"  Oracle likely : STATIC (moved <0.5% — will resolve UP by default if no update)")
    print(f"  secs_left     : {secs_left:.0f}s")


if __name__ == "__main__":
    ok_cl = check_chainlink()
    ok_mkt, ptb, yes_p = check_market()

    token_y = None
    if ok_mkt:
        now_ts  = int(time.time())
        slug_ts = (now_ts // 300) * 300
        for offset in range(-1, 4):
            st  = slug_ts + offset * 300
            slug = f"btc-updown-5m-{st}"
            end_ts = st + 300
            secs_left = end_ts - now_ts
            if secs_left < 10:
                continue
            try:
                r = requests.get(f"{GAMMA}/events", params={"slug": slug}, timeout=6)
                if r.ok and r.json():
                    ev = r.json()[0]
                    mkts = ev.get("markets", [])
                    if mkts:
                        clob_ids = json.loads(mkts[0].get("clobTokenIds", "[]"))
                        token_y  = clob_ids[0] if clob_ids else None
                        break
            except Exception:
                pass

    btc = check_binance()
    check_clob(token_y)

    if ok_mkt and btc > 0:
        now_ts    = int(time.time())
        slug_ts   = (now_ts // 300) * 300
        secs_left = (slug_ts + 300) - now_ts
        signal_snapshot(btc, ptb, yes_p, secs_left)

    print("\n=== VERDICT ===")
    issues = []
    if not ok_cl:
        issues.append("Chainlink RPC unreachable")
    if not ok_mkt:
        issues.append("No active BTC5M market")
    if btc <= 0:
        issues.append("Binance REST unreachable")
    if issues:
        print("  NOT READY:")
        for i in issues:
            print(f"    - {i}")
    else:
        print("  READY TO GO LIVE")
        print("  Set LIVE_TRADING=true in .env to enable real trades.")

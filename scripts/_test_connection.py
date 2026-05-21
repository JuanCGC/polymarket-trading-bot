"""Quick connection test: Binance ticks + Poly market + Chainlink."""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import requests
import websockets

GAMMA   = "https://gamma-api.polymarket.com"
CLOB    = "https://clob.polymarket.com"
BINANCE_WS = "wss://stream.binance.com:9443/ws/btcusdt@trade"


# ── 1. Binance WebSocket ──────────────────────────────────────────────────────

async def test_binance(n_ticks=5):
    print("\n=== 1. Binance WebSocket ===")
    ticks = []
    try:
        async with websockets.connect(BINANCE_WS, ping_interval=20) as ws:
            print(f"  Connected. Waiting for {n_ticks} ticks...")
            t0 = time.time()
            while len(ticks) < n_ticks:
                raw  = await asyncio.wait_for(ws.recv(), timeout=8.0)
                data = json.loads(raw)
                p    = float(data["p"])
                ticks.append(p)
                print(f"  tick {len(ticks)}: ${p:,.2f}  isMaker={data.get('m')}", flush=True)
            elapsed = time.time() - t0
            print(f"  {n_ticks} ticks in {elapsed:.2f}s ({n_ticks/elapsed:.1f}/s)")
            print(f"  STATUS: OK  |  last price: ${ticks[-1]:,.2f}")
            return ticks[-1]
    except Exception as e:
        print(f"  STATUS: FAIL — {e}")
        return 0.0


# ── 2. Current BTC5M market ───────────────────────────────────────────────────

def test_market():
    print("\n=== 2. Poly BTC5M Market ===")
    now_ts  = int(time.time())
    slug_ts = (now_ts // 300) * 300
    for offset in range(-1, 4):
        st        = slug_ts + offset * 300
        slug      = f"btc-updown-5m-{st}"
        secs_left = st + 300 - now_ts
        if secs_left < 5:
            continue
        try:
            r = requests.get(f"{GAMMA}/events", params={"slug": slug}, timeout=6)
            if not r.ok or not r.json():
                continue
            ev   = r.json()[0]
            mkts = ev.get("markets", [])
            if not mkts:
                continue
            m     = mkts[0]
            meta  = ev.get("eventMetadata") or {}
            ptb   = float(meta.get("priceToBeat") or 0)
            op    = json.loads(m.get("outcomePrices", "[0.5,0.5]"))
            yes_p = float(op[0])
            clob_ids = json.loads(m.get("clobTokenIds", "[]"))
            tok_y = clob_ids[0] if clob_ids else None
            tok_n = clob_ids[1] if len(clob_ids) > 1 else None
            print(f"  slug:      {slug}")
            print(f"  secs_left: {secs_left:.0f}s")
            print(f"  yes_price: {yes_p:.3f}")
            print(f"  ptb:       ${ptb:,.2f}" if ptb else "  ptb:       MISSING (will use Chainlink live)")
            print(f"  token_yes: {tok_y[:20]}..." if tok_y else "  token_yes: MISSING")
            print(f"  token_no:  {tok_n[:20]}..." if tok_n else "  token_no:  MISSING")
            return tok_y, tok_n, yes_p, secs_left
        except Exception as e:
            print(f"  {slug}: {e}")
    print("  STATUS: NO MARKET")
    return None, None, 0.5, 0


# ── 3. CLOB depth ─────────────────────────────────────────────────────────────

def test_clob(token_yes, token_no):
    print("\n=== 3. Poly CLOB Depth ===")
    for label, tid in [("YES", token_yes), ("NO", token_no)]:
        if not tid:
            print(f"  {label}: no token_id")
            continue
        try:
            r = requests.get(f"{CLOB}/book", params={"token_id": tid}, timeout=5)
            if not r.ok:
                print(f"  {label}: HTTP {r.status_code}")
                continue
            data     = r.json()
            bids     = data.get("bids", [])
            asks     = data.get("asks", [])
            bid_vol  = sum(float(b["size"]) for b in bids)
            ask_vol  = sum(float(a["size"]) for a in asks)
            best_bid = max((float(b["price"]) for b in bids), default=0)
            best_ask = min((float(a["price"]) for a in asks), default=1)
            spread   = best_ask - best_bid
            total    = bid_vol + ask_vol
            status   = "OK" if total >= 20 and spread <= 0.05 else "WARN"
            print(f"  {label}: bid={best_bid:.3f} ask={best_ask:.3f} spread={spread:.3f} "
                  f"depth={total:.0f}sh  [{status}]")
        except Exception as e:
            print(f"  {label}: {e}")


# ── 4. Chainlink ──────────────────────────────────────────────────────────────

def test_chainlink():
    print("\n=== 4. Chainlink Oracle ===")
    try:
        from chainlink_prices import get_latest_round
        result = get_latest_round()
        if result:
            rid, price, updated_at = result
            age = int(time.time()) - updated_at
            print(f"  round_id:  {rid}")
            print(f"  price:     ${price:,.2f}")
            print(f"  age:       {age}s ago")
            print(f"  STATUS:    OK")
            return price
        print("  STATUS: FAIL — no data")
    except Exception as e:
        print(f"  STATUS: FAIL — {e}")
    return 0.0


# ── 5. Signal snapshot ────────────────────────────────────────────────────────

def signal_snapshot(btc: float, cl: float, ptb: float, yes_p: float, secs_left: float):
    print("\n=== 5. Signal Snapshot ===")
    if btc <= 0:
        print("  SKIP — no BTC price")
        return
    ref = ptb if ptb > 0 else cl
    if ref <= 0:
        print("  SKIP — no price_to_beat")
        return
    delta     = btc - ref
    delta_pct = delta / ref * 100
    gap_est   = yes_p - 0.5
    print(f"  BTC (Binance):     ${btc:,.2f}")
    print(f"  Chainlink live:    ${cl:,.2f}")
    print(f"  Strike (ptb/cl):   ${ref:,.2f}")
    print(f"  BTC vs strike:     ${delta:+,.2f}  ({delta_pct:+.3f}%)")
    print(f"  Poly yes_price:    {yes_p:.3f}")
    print(f"  secs_left:         {secs_left:.0f}s")
    if abs(delta_pct) >= 0.5:
        print(f"  Oracle expect:     {'UPDATED → UP' if delta > 0 else 'UPDATED → DOWN'} (moved >{0.5}%)")
    else:
        print(f"  Oracle expect:     STATIC (moved <0.5%) -> resolves UP by default")
    in_window = 45 <= secs_left <= 200
    print(f"  Trade window:      {'YES' if in_window else f'NO ({secs_left:.0f}s — need 45-200s)'}")


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    btc = await test_binance(n_ticks=5)
    tok_y, tok_n, yes_p, secs_left = test_market()
    test_clob(tok_y, tok_n)
    cl = test_chainlink()

    ptb = 0.0
    if tok_y:
        now_ts  = int(time.time())
        slug_ts = (now_ts // 300) * 300
        for offset in range(-1, 4):
            st   = slug_ts + offset * 300
            slug = f"btc-updown-5m-{st}"
            try:
                r = requests.get(f"{GAMMA}/events", params={"slug": slug}, timeout=5)
                if r.ok and r.json():
                    meta = r.json()[0].get("eventMetadata") or {}
                    ptb  = float(meta.get("priceToBeat") or 0)
                    if ptb > 0:
                        break
            except Exception:
                pass

    signal_snapshot(btc, cl, ptb, yes_p, secs_left)

    print("\n=== VERDICT ===")
    ok = btc > 0 and tok_y is not None and cl > 0
    print("  READY" if ok else "  NOT READY — check issues above")

asyncio.run(main())

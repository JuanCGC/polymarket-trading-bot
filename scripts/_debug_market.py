"""Debug: what does Gamma return for current BTC5M market?"""
import json, requests, time, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

GAMMA_EVENTS  = "https://gamma-api.polymarket.com/events"
GAMMA_MARKETS = "https://gamma-api.polymarket.com/markets"

now_ts  = int(time.time())
slug_ts = (now_ts // 300) * 300
for offset in range(-1, 4):
    st    = slug_ts + offset * 300
    slug  = f"btc-updown-5m-{st}"
    end_ts = st + 300
    secs_left = end_ts - now_ts
    if secs_left < 10:
        continue

    print(f"\n--- slug: {slug} ({secs_left:.0f}s left) ---")

    # Test /events endpoint
    r = requests.get(GAMMA_EVENTS, params={"slug": slug}, timeout=6)
    if r.ok and r.json():
        ev   = r.json()[0]
        meta = ev.get("eventMetadata") or {}
        mkts = ev.get("markets", [])
        print(f"[/events]  eventMetadata keys: {list(meta.keys())}")
        print(f"[/events]  priceToBeat: {meta.get('priceToBeat', 'MISSING')}")
        if mkts:
            m = mkts[0]
            print(f"[/events]  market keys: {[k for k in m.keys() if 'price' in k.lower() or 'clob' in k.lower() or 'outcome' in k.lower()]}")
            print(f"[/events]  outcomePrices: {m.get('outcomePrices')}")
            print(f"[/events]  clobTokenIds: {m.get('clobTokenIds', '')[:60]}")
    else:
        print(f"[/events]  no data")

    # Test /markets endpoint
    r2 = requests.get(GAMMA_MARKETS, params={"slug": slug}, timeout=6)
    if r2.ok and r2.json():
        mkts2 = r2.json()
        if mkts2:
            m2 = mkts2[0]
            ev2 = m2.get("events", [{}])[0] if m2.get("events") else {}
            meta2 = ev2.get("eventMetadata") or m2.get("eventMetadata") or {}
            print(f"[/markets] market top-level keys (price-related): {[k for k in m2.keys() if 'price' in k.lower() or 'beat' in k.lower() or 'clob' in k.lower()]}")
            print(f"[/markets] priceToBeat: {meta2.get('priceToBeat', 'MISSING')}")
            print(f"[/markets] outcomePrices: {m2.get('outcomePrices')}")
            clob_raw = m2.get("clobTokenIds") or ""
            print(f"[/markets] clobTokenIds: {clob_raw[:60]}")
    else:
        print(f"[/markets] no data (status {r2.status_code})")

    break

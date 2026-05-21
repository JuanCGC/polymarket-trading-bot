import requests, json, time, sys
sys.stdout.reconfigure(encoding="utf-8")

GAMMA = "https://gamma-api.polymarket.com"
CLOB  = "https://clob.polymarket.com"
now_ts  = int(time.time())
slug_ts = (now_ts // 300) * 300

print("=== Market Scan ===")
found = 0
for offset in range(-1, 4):
    st = slug_ts + offset * 300
    slug = f"btc-updown-5m-{st}"
    secs_left = st + 300 - now_ts
    if secs_left < 0:
        continue
    try:
        r = requests.get(f"{GAMMA}/events", params={"slug": slug}, timeout=5)
        if r.ok and r.json():
            ev   = r.json()[0]
            mkts = ev.get("markets", [])
            liq  = float(ev.get("liquidity") or 0)
            if mkts:
                m        = mkts[0]
                op       = json.loads(m.get("outcomePrices", "[0.5,0.5]"))
                clob_ids = json.loads(m.get("clobTokenIds", "[]"))
                tok_y    = clob_ids[0] if clob_ids else None
                in_win   = "IN_WINDOW" if 45 <= secs_left <= 200 else "OUT_OF_WINDOW"
                print(f"  {slug}")
                print(f"    secs_left={secs_left:.0f}s  yes={float(op[0]):.3f}  liq={liq:.0f}  [{in_win}]")
                if tok_y:
                    r2   = requests.get(f"{CLOB}/book", params={"token_id": tok_y}, timeout=4)
                    if r2.ok:
                        data = r2.json()
                        bids = data.get("bids", [])
                        asks = data.get("asks", [])
                        bb   = max((float(b["price"]) for b in bids), default=0)
                        ba   = min((float(a["price"]) for a in asks), default=1)
                        mid  = (bb + ba) / 2
                        spread = ba - bb
                        print(f"    CLOB: bid={bb:.3f} ask={ba:.3f} mid={mid:.3f} spread={spread:.3f}")
                found += 1
        else:
            print(f"  {slug}: no market found")
    except Exception as e:
        print(f"  {slug}: ERROR {e}")

print(f"\nTotal found: {found} markets")

print("\n=== Binance REST ===")
try:
    r = requests.get("https://api.binance.com/api/v3/ticker/price",
                     params={"symbol": "BTCUSDT"}, timeout=5)
    print(f"  BTC: ${float(r.json()['price']):,.2f}  OK")
except Exception as e:
    print(f"  ERROR: {e}")

print("\n=== Slug cache (last status) ===")
try:
    import os, sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
    d = json.load(open("logs/status_5min.json"))
    print(f"  state:          {d.get('state')}")
    print(f"  btc_price:      ${d.get('btc_price', 0):,.2f}")
    print(f"  current_market: {d.get('current_market')}")
    print(f"  chainlink_live: ${d.get('chainlink_live', 0):,.2f}")
    ts = d.get("timestamp", "")
    print(f"  timestamp:      {ts}")
except Exception as e:
    print(f"  ERROR: {e}")

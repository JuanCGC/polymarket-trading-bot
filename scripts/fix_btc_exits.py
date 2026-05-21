"""
Backfill btc_exit and btc_move in pnl_5min.json using Chainlink oracle prices.
Run standalone while bot is stopped or between trades.
"""
import json, re, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from chainlink_prices import get_btc_price_at
from datetime import datetime, timezone, timedelta
from strategies.btc_5min_strategy import BTC5MinStrategy

PNL_FILE  = "logs/pnl_5min.json"
PAT_END   = r'(\w+\s+\d+),\s*(?:\d{1,2}:\d{2}(?:\s*[AP]M)?)\s*[-–]\s*(\d{1,2}:\d{2}(?:\s*[AP]M)?)\s*E'

year      = datetime.now(timezone.utc).year
month     = datetime.now(timezone.utc).month
et_offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)

with open(PNL_FILE, encoding="utf-8") as f:
    data = json.load(f)

trades  = data.get("trades", [])
updated = 0
skipped = 0

print(f"Processing {len(trades)} trades...\n")
print(f"{'TIME':<12} {'SIDE':<4} {'TARGET':>10} {'OLD_EXIT':>10} {'NEW_EXIT':>10} {'DELTA':>8} {'WIN':<5} STATUS")
print("-" * 80)

for t in trades:
    if not t.get("btc_target"):
        skipped += 1
        continue

    m = re.search(PAT_END, t.get("market", ""), re.IGNORECASE)
    if not m:
        skipped += 1
        continue

    try:
        date_str  = m.group(1).strip()
        end_naive = BTC5MinStrategy._parse_hhmm(m.group(2).strip())
        end_et    = datetime.strptime(f"{date_str} {year}", "%B %d %Y").replace(
            hour=end_naive.hour, minute=end_naive.minute,
            second=0, microsecond=0, tzinfo=timezone(et_offset),
        )
        end_ts = int(end_et.timestamp())
        cl_price = get_btc_price_at(end_ts, tolerance_sec=120)

        if not cl_price:
            print(f"{t['time']:<12} {t['side']:<4} {t.get('btc_target',0):>10.2f} {'':>10} {'NO DATA':>10} {'':>8} {str(t.get('win','')):5} SKIP (chainlink timeout)")
            skipped += 1
            continue

        old_exit  = t.get("btc_exit", 0.0)
        entry     = t.get("btc_entry", 0.0)
        new_move  = round(cl_price - entry, 2) if entry else 0.0
        target    = t.get("btc_target", 0.0)

        # Verify logic: YES wins if cl_price > target, NO wins if cl_price <= target
        win        = t.get("win")
        win_flag   = t.get("side") == "YES" and cl_price > target or \
                     t.get("side") == "NO"  and cl_price <= target
        consistent = "OK" if win_flag == win else "BUG"

        t["btc_exit"] = round(cl_price, 2)
        t["btc_move"] = new_move
        updated += 1

        print(f"{t['time']:<12} {t['side']:<4} {target:>10.2f} {old_exit:>10.2f} {cl_price:>10.2f} {new_move:>+8.2f} {str(win):5} {consistent}")
    except Exception as e:
        print(f"{t['time']:<12} ERROR: {e}")
        skipped += 1

# Save atomically
tmp = PNL_FILE + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
os.replace(tmp, PNL_FILE)

print(f"\nDone. Updated: {updated} | Skipped: {skipped}")
print("Restart bot or refresh dashboard to see changes.")

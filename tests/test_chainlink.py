import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from chainlink_prices import _get_latest, _extract_phase_and_agg, _get_round, get_btc_price_at
from datetime import datetime, timezone, timedelta

print("=== latestRoundData() ===")
latest = _get_latest()
if not latest:
    print("FAILED — no response from any RPC")
    sys.exit(1)

rid, price, started, updated = latest
phase, agg = _extract_phase_and_agg(rid)
print(f"  roundId:  {rid}  (phase={phase}, agg={agg})")
print(f"  price:    ${price:,.2f}")
print(f"  updated:  {datetime.fromtimestamp(updated, tz=timezone.utc)}")

# Sample a few rounds near the target time
et = timedelta(hours=-4)
target_ts = int(datetime(2026, 5, 14, 11, 5, 0, tzinfo=timezone(et)).timestamp())
print(f"\n=== Target: 11:05AM ET = ts {target_ts} ({datetime.fromtimestamp(target_ts, tz=timezone.utc)}) ===")

# Chainlink updates ~1-2x per hour on Polygon for BTC. Binary search.
price_at = get_btc_price_at(target_ts, tolerance_sec=600)
print(f"  Chainlink BTC price: {price_at}")

# Also test the 11:00AM-11:05AM anomalous trade (12:09 local)
print("\n=== All anomalous trades ===")
windows = [
    ("11:05AM ET close", datetime(2026,5,14,11,5,0,tzinfo=timezone(et))),
    ("11:00AM ET close", datetime(2026,5,14,11,0,0,tzinfo=timezone(et))),
    ("10:35AM ET close", datetime(2026,5,14,10,35,0,tzinfo=timezone(et))),
    ("9:00AM ET close",  datetime(2026,5,14,9,0,0,tzinfo=timezone(et))),
    ("8:55AM ET close",  datetime(2026,5,14,8,55,0,tzinfo=timezone(et))),
]
for label, dt in windows:
    ts = int(dt.timestamp())
    p  = get_btc_price_at(ts, tolerance_sec=600)
    print(f"  {label}: ${p:,.2f}" if p else f"  {label}: NOT FOUND")

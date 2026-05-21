import json
from collections import defaultdict
from datetime import datetime

DECISIONS_FILE = "logs/decisions.jsonl"
TRADES_FILE    = "logs/trades.jsonl"

# Load all decisions
decisions = []
with open(DECISIONS_FILE, encoding="utf-8") as f:
    for line in f:
        try: decisions.append(json.loads(line.strip()))
        except: pass

btc5m = [d for d in decisions if d.get("tag") == "BTC5M-STRAT"]

# Group by market
by_market = defaultdict(list)
for d in btc5m:
    by_market[d.get("market", "unknown")].append(d)

print(f"Total BTC5M decisions: {len(btc5m)}")
print(f"Unique markets seen:   {len(by_market)}")

# Action breakdown
actions = defaultdict(int)
for d in btc5m:
    actions[d.get("action", "?")] += 1
print(f"\nAction breakdown:")
for k, v in sorted(actions.items(), key=lambda x: -x[1]):
    print(f"  {k:12} {v:4}")

# Markets with NO decision at all (only skips)
print(f"\nLast 20 markets and what happened:")
markets_sorted = sorted(by_market.items(), key=lambda x: x[0])[-20:]
for mkt, decisions_list in markets_sorted:
    acts = [d.get("action") for d in decisions_list]
    reasons = [d.get("reason","")[:40] for d in decisions_list if d.get("action") != "TRADE"]
    print(f"  {mkt[:40]:42} => {acts} {reasons[0] if reasons else ''}")

# Check if any 5-min windows were missed (no decision logged)
print(f"\nSKIP reasons breakdown:")
skip_reasons = defaultdict(int)
for d in btc5m:
    if d.get("action") == "SKIP":
        skip_reasons[d.get("reason","?")[:60]] += 1
for k, v in sorted(skip_reasons.items(), key=lambda x: -x[1]):
    print(f"  {v:3}x  {k}")

# Find missing windows (gaps > 10 min between consecutive decisions)
print(f"\nGaps > 10 min between decisions (missing windows?):")
times = []
for d in btc5m:
    t = d.get("time","")
    try:
        h, m, s = map(int, t.split(":"))
        times.append(h*3600 + m*60 + s)
    except: pass
times.sort()
for i in range(1, len(times)):
    gap = times[i] - times[i-1]
    if gap > 600:
        h1,m1 = divmod(times[i-1]//60, 60)
        h2,m2 = divmod(times[i]//60, 60)
        print(f"  {h1:02d}:{m1:02d} -> {h2:02d}:{m2:02d} = {gap//60}min gap (missed ~{gap//300} windows)")

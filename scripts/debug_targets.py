"""
Debug: verifica que cada slug generado por el backfill apunta al evento correcto
y que el priceToBeat retornado coincide con el resultado real del trade.
"""
import json, re, requests
from datetime import datetime, timezone, timedelta

PNL_FILE = "logs/pnl_5min.json"

def parse_hhmm(t_str: str) -> datetime:
    t = t_str.replace(" ", "")
    for fmt in ("%I:%M%p", "%H:%M"):
        try:
            return datetime.strptime(t, fmt)
        except ValueError:
            continue
    raise ValueError(f"Cannot parse: {t_str!r}")

def market_to_slug(market: str, year: int, et_offset: timedelta) -> tuple[str, int] | tuple[None, None]:
    pat = r'(\w+\s+\d+),\s*(\d{1,2}:\d{2}(?:\s*[AP]M)?)\s*[-–]'
    m = re.search(pat, market, re.IGNORECASE)
    if not m:
        return None, None
    date_str    = m.group(1).strip()
    start_naive = parse_hhmm(m.group(2).strip())
    dt_et = datetime.strptime(f"{date_str} {year}", "%B %d %Y").replace(
        hour=start_naive.hour, minute=start_naive.minute,
        second=0, microsecond=0, tzinfo=timezone(et_offset),
    )
    slug_ts = int(dt_et.timestamp())
    return f"btc-updown-5m-{slug_ts}", slug_ts

def fetch_price_to_beat(slug: str) -> float:
    try:
        r = requests.get("https://gamma-api.polymarket.com/events",
                         params={"slug": slug}, timeout=5)
        events = r.json()
        if not events:
            return 0.0
        meta = events[0].get("eventMetadata") or {}
        return float(meta.get("priceToBeat") or 0.0)
    except Exception as e:
        return 0.0

def main():
    with open(PNL_FILE, encoding="utf-8") as f:
        data = json.load(f)

    year      = datetime.now(timezone.utc).year
    month     = datetime.now(timezone.utc).month
    et_offset = timedelta(hours=-4 if 3 <= month <= 11 else -5)

    print(f"{'TIME':<12} {'SIDE':<4} {'STORED_TARGET':>14} {'API_TARGET':>12} {'EXIT':>10} {'RESULT':<6} {'MATCH?':<7} MARKET")
    print("-" * 120)

    for t in data.get("trades", []):
        slug, slug_ts = market_to_slug(t.get("market", ""), year, et_offset)
        if slug is None:
            print(f"{t['time']:<12} PARSE FAIL — {t['market']}")
            continue

        api_ptb    = fetch_price_to_beat(slug)
        stored_ptb = t.get("btc_target", 0.0)
        win        = t.get("win")
        side       = t.get("side", "?")
        btc_exit   = t.get("btc_exit", 0.0)

        # Expected result based on api_ptb
        if api_ptb and btc_exit:
            expected_win = btc_exit > api_ptb if side == "YES" else btc_exit <= api_ptb
            matches = "OK" if expected_win == win else "BUG"
        else:
            matches = "N/A"

        slug_dt = datetime.fromtimestamp(slug_ts, tz=timezone.utc).strftime("%H:%M UTC")
        print(f"{t['time']:<12} {side:<4} {stored_ptb:>14.2f} {api_ptb:>12.2f} {btc_exit:>10.2f} "
              f"{'WIN' if win else 'LOSS':<6} {matches:<7} [{slug_dt}] {t['market']}")

if __name__ == "__main__":
    main()

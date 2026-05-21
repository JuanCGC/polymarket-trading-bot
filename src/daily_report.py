import json
import os
from datetime import datetime
from dotenv import load_dotenv


def compute_trade_stats(trades: list) -> dict:
    """Pre-compute win rate and P&L stats from trades list."""
    if not trades:
        return {"count": 0}

    total_bet   = sum(t.get("bet", 0) for t in trades)
    yes_count   = sum(1 for t in trades if t.get("side") == "YES")
    no_count    = len(trades) - yes_count
    avg_gap     = sum(abs(t.get("gap", 0)) for t in trades) / len(trades)
    avg_prob    = sum(t.get("prob", 0.5) for t in trades) / len(trades)

    # By type
    by_type: dict[str, int] = {}
    for t in trades:
        mtype = t.get("market_type", t.get("action", "unknown"))
        by_type[mtype] = by_type.get(mtype, 0) + 1

    # Win rate — resolved_trades.jsonl has pre-computed win/pnl fields.
    # No need for API calls to _resolve_market.
    wins = losses = pending = 0
    pnl  = 0.0
    for t in trades:
        win_field = t.get("win")
        pnl_field = t.get("pnl")
        if win_field is True:
            wins += 1
            pnl  += pnl_field if pnl_field is not None else 0.0
        elif win_field is False:
            losses += 1
            pnl    += pnl_field if pnl_field is not None else -t.get("bet", 0)
        else:
            pending += 1  # win=None means unresolved

    win_rate = round(wins / (wins + losses), 3) if (wins + losses) > 0 else None

    return {
        "count":        len(trades),
        "total_bet":    round(total_bet, 2),
        "yes_count":    yes_count,
        "no_count":     no_count,
        "avg_gap_pct":  round(avg_gap * 100, 2),
        "avg_entry_prob": round(avg_prob, 3),
        "by_type":      by_type,
        "wins":         wins,
        "losses":       losses,
        "pending":      pending,
        "win_rate":     win_rate,
        "simulated_pnl": round(pnl, 2),
    }


def generate_daily_report():
    # Resolve project root so .env is loaded correctly regardless of cwd
    root_dir = os.path.dirname(os.path.dirname(__file__))
    load_dotenv(os.path.join(root_dir, ".env"))

    if not os.getenv("GEMINI_API_KEY"):
        print("GEMINI_API_KEY not configured — cannot generate daily report.")
        return

    from datetime import timezone, timedelta
    _month = datetime.now(timezone.utc).month
    _et_tz = timezone(timedelta(hours=-4 if 3 <= _month <= 11 else -5))
    today_str = datetime.now(_et_tz).strftime("%Y-%m-%d")
    
    # Read resolved trades — has correct bet/side/win/pnl fields for compute_trade_stats.
    # trades.jsonl uses executor format (nested order dict) which is incompatible.
    trades = []
    trades_path = os.path.join(root_dir, "logs", "resolved_trades.jsonl")
    try:
        if os.path.exists(trades_path):
            with open(trades_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip(): continue
                    try:
                        data = json.loads(line)
                        if data.get("date", "") == today_str:
                            trades.append(data)
                    except Exception:
                        pass
    except Exception as e:
        print(f"Warning reading trades: {e}")

    # Read audit log
    audit_logs = []
    audit_path = os.path.join(root_dir, "logs", "audit.json")
    try:
        if os.path.exists(audit_path):
            with open(audit_path, "r", encoding="utf-8") as f:
                audit_logs = json.load(f)
    except Exception as e:
        print(f"Warning reading audit logs: {e}")

    stats = compute_trade_stats(trades)

    prompt = f"""You are an expert quantitative trading analyst reviewing a Polymarket paper-trading bot.
Write a concise Daily Post-Market Report for {today_str} in Markdown.

Include:
1. **Executive Summary** — trade count, total simulated bet, win rate, simulated P&L.
2. **Signal Quality** — average gap at entry, YES/NO split, breakdown by market type.
3. **Highlights** — CRITICO overrides, logic arb fires, Gemini blocks, notable gaps.
4. **Pending** — trades not yet resolved (market still open).
5. **Conclusion** — one specific improvement suggestion based on the data.

Pre-computed stats:
{json.dumps(stats, indent=2)}

Raw trades:
{json.dumps(trades, indent=2)}

Audit log (gaps > 4%):
{json.dumps(audit_logs[-50:], indent=2)}

Respond with ONLY the Markdown report — no preamble.
"""
    
    from google import genai
    from google.genai import types
    
    try:
        client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
        response = client.models.generate_content(
            model="gemini-2.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.3,
            ),
        )
        report_text = response.text
        
        os.makedirs(os.path.join(root_dir, "logs"), exist_ok=True)
        out_file = os.path.join(root_dir, "logs", f"daily_report_{today_str}.md")
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(report_text)
            
        print(f"Daily report generated: {out_file}")
    except Exception as e:
        print(f"Error generating daily report: {e}")

if __name__ == "__main__":
    generate_daily_report()

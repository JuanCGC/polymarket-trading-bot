import json
import os
from datetime import datetime, timezone
from google import genai
from dotenv import load_dotenv

load_dotenv()

class PostMortemAnalyzer:
    """
    Strategic analyzer. Reviews trade history with Gemini to detect biases,
    recurring errors, and improvement opportunities.
    """
    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY")
        self.client = genai.Client(api_key=api_key) if api_key else None
        self.log_path   = os.path.join("logs", "resolved_trades.jsonl")
        self.news_path  = os.path.join("logs", "news_history.jsonl")
        self.report_path = os.path.join("logs", "strategic_report_{period}.json")

    def run_audit(self, period: str = "today"):
        """Run full trade history audit. period: today | 7d | 30d | all"""
        if not self.client:
            return {"error": "No Gemini API Key found in .env"}

        trades = self._load_trades()
        if len(trades) < 5:
            return {"error": f"Not enough resolved trades to analyze ({len(trades)} found, need ≥5)."}

        now = datetime.now(timezone.utc)
        if period == "today":
            cutoff = now.strftime("%Y-%m-%d")
            target_trades = [t for t in trades if t.get("date") == cutoff]
        elif period == "7d":
            from datetime import timedelta
            cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%d")
            target_trades = [t for t in trades if t.get("date", "") >= cutoff]
        elif period == "30d":
            from datetime import timedelta
            cutoff = (now - timedelta(days=30)).strftime("%Y-%m-%d")
            target_trades = [t for t in trades if t.get("date", "") >= cutoff]
        else:  # all
            target_trades = trades

        if len(target_trades) < 5:
            target_trades = trades[-50:]  # fallback if period has few trades

        news_context = self._load_news_context(target_trades)
        summary = self._prepare_summary(target_trades, news_context)
        report = self._ask_gemini(summary)
        
        if "error" not in report:
            report["period"] = period
            self._save_report(report, period)
        return report

    def _load_trades(self):
        if not os.path.exists(self.log_path):
            return []
        trades = []
        try:
            with open(self.log_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        t = json.loads(line)
                        # Build ISO timestamp from date + time fields
                        if "date" in t and "time" in t and "_ts" not in t:
                            t["_ts"] = f"{t['date']}T{t['time']}"
                        trades.append(t)
                    except Exception:
                        pass
        except Exception as e:
            print(f"[POST-MORTEM] Error loading trades: {e}")
        return trades

    def _load_news_context(self, trades: list) -> dict:
        """
        For each trade, find HIGH IMPACT news headlines published within ±30 min.
        Returns dict keyed by trade index.
        """
        if not os.path.exists(self.news_path):
            return {}
        news_entries = []
        try:
            with open(self.news_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        try:
                            news_entries.append(json.loads(line))
                        except Exception:
                            pass
        except Exception:
            return {}

        context = {}
        for i, trade in enumerate(trades):
            trade_time_str = trade.get("_ts") or trade.get("time", "")
            try:
                trade_ts = datetime.fromisoformat(trade_time_str.replace("Z", "+00:00")).timestamp()
            except Exception:
                continue
            window = 1800  # ±30 min
            nearby = []
            for n in news_entries:
                if not n.get("high_impact"):
                    continue
                try:
                    ts_n = datetime.fromisoformat(n["ts"].replace("Z", "+00:00")).timestamp()
                    if abs(ts_n - trade_ts) <= window:
                        nearby.append(n)
                except Exception:
                    pass
            if nearby:
                context[i] = [n["title"] for n in nearby[:5]]
        return context

    def _prepare_summary(self, trades, news_context: dict = None):
        wins      = sum(1 for t in trades if t.get("win") is True)
        losses    = sum(1 for t in trades if t.get("win") is False)
        total_pnl = sum(t.get("pnl", 0) for t in trades)
        wr        = wins / max(wins + losses, 1)
        yes_w = sum(1 for t in trades if t.get("win") is True  and t.get("side") == "YES")
        yes_l = sum(1 for t in trades if t.get("win") is False and t.get("side") == "YES")
        no_w  = sum(1 for t in trades if t.get("win") is True  and t.get("side") == "NO")
        no_l  = sum(1 for t in trades if t.get("win") is False and t.get("side") == "NO")
        lines = [
            f"SUMMARY: {len(trades)} resolved trades | {wins}W/{losses}L | WR: {wr:.1%} | Total PNL: ${total_pnl:.2f}",
            f"BY SIDE: YES {yes_w}W/{yes_l}L ({yes_w/max(yes_w+yes_l,1):.0%}) | NO {no_w}W/{no_l}L ({no_w/max(no_w+no_l,1):.0%})",
            "=" * 40,
        ]
        for i, t in enumerate(trades):
            pnl    = t.get("pnl", 0)
            win    = t.get("win")
            result = "WIN" if win else ("LOSS" if win is False else "OPEN")
            gap    = t.get("gap", 0)
            lines.append(f"TRADE #{i+1}:  [{result}]")
            lines.append(f"  Market:  {t.get('market', '?')}")
            lines.append(f"  Side:    {t.get('side','?')} | Bet: ${t.get('bet',0):.2f} | PNL: ${pnl:.2f}")
            lines.append(f"  Gap:     {gap*100:+.1f}% | Strategy: {t.get('tag','?')}")
            lines.append(f"  Date:    {t.get('date','?')} {t.get('time','?')}")
            if news_context and i in news_context:
                lines.append(f"  News (±30min):")
                for headline in news_context[i]:
                    lines.append(f"    - {headline}")
            lines.append("-" * 30)
        return "\n".join(lines)

    def _ask_gemini(self, summary):
        prompt = f"""You are a Chief Risk Officer (CRO) and Quantitative Trading Strategist.
Your mission is to perform a Post-Mortem on the trade history of a Polymarket arbitrage bot.
Each trade includes, when available, HIGH IMPACT news published within a ±30-minute window.
Use that news context to evaluate whether entries and exits were justified by the actual information flow.

TRADE HISTORY (with news context):
{summary}

ANALYZE THE FOLLOWING:
1. BIASES: Is the bot being overly optimistic? Is it ignoring warning signals?
2. ENTRY QUALITY: Were the buy rationales sound or noise-driven? Do they align with the news at the time?
3. EXIT MANAGEMENT: Were TP/SL exits timely, or did the market move too fast?
4. PATTERNS: Is there any asset (BTC, ETH, XRP) where we are underperforming most?
5. NEWS-TRADE CORRELATION: Do the HIGH IMPACT news items present at trade time support or contradict the decisions made?

Return a JSON strictly matching this schema:
{{
  "overall_status": "OK | WARNING | CRITICAL",
  "summary_analysis": "<one executive paragraph on current performance>",
  "key_findings": ["finding 1", "finding 2", "finding 3"],
  "strategic_directives": [
    "Directive 1: Do X to avoid Y",
    "Directive 2: Adjust parameter Z"
  ],
  "win_rate_analysis": "<comment on actual vs estimated probability>",
  "confidence_score": 0.0-1.0
}}
"""
        try:
            from google.genai import types
            response = self.client.models.generate_content(
                model="gemini-2.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2
                )
            )
            # Strip markdown fences Gemini may wrap around JSON
            raw_text = response.text.strip()
            if raw_text.startswith("```"):
                # handles ```json\n...\n``` and ```\n...\n```
                raw_text = raw_text.split("\n", 1)[-1]  # drop first line (``` or ```json)
                raw_text = raw_text.rstrip("`").strip()
            return json.loads(raw_text)
        except Exception as e:
            return {"error": f"Gemini Audit failed: {str(e)}"}

    def _save_report(self, report, period: str = "today"):
        os.makedirs("logs", exist_ok=True)
        report["generated_at"] = datetime.now(timezone.utc).isoformat()
        path = self.report_path.replace("{period}", period)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

if __name__ == "__main__":
    analyzer = PostMortemAnalyzer()
    print("[POST-MORTEM] Starting strategic audit...")
    res = analyzer.run_audit()
    print(json.dumps(res, indent=2, ensure_ascii=False))

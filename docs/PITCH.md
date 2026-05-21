# Polymarket Trading Bot — Technical Pitch

---

## What Does It Do?

An autonomous trading bot that operates on **Polymarket**, the world's largest prediction market platform (over $1B in volume). The bot detects mispriced markets and places bets before the market self-corrects.

It runs continuously, makes decisions in milliseconds, and uses AI to interpret macro news in real time — across four crypto assets simultaneously.

---

## The Opportunity

Prediction market prices are set by human traders who:
- React slowly to macro signals (Fed decisions, dollar movements, inflation data)
- Miss breaking news in the 30–90 second window before the crowd reacts
- Don't cross-reference price momentum, on-chain whale movements, and macro events simultaneously

The bot exploits these windows. When the market is wrong, it bets first.

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Language | Python 3.11 |
| Concurrency | `asyncio` — 5 strategies running in parallel |
| Price feed | `websockets` — persistent push connection to Binance |
| Fast AI | **Groq API** (llama-3.3-70b) — price analysis in ~200ms |
| Deep AI | **Google Gemini 2.5 Flash** — news reasoning in ~800ms |
| Trade execution | **Polymarket CLOB API** via `py-clob-client` on Polygon blockchain |
| Dashboard | **Flask** + Chart.js — web panel at localhost:5000 |
| News parsing | `feedparser` (RSS) + `requests` (REST APIs) |
| Config | `python-dotenv` |
| Deploy | Windows 11, Windows Task Scheduler for automated hours |

---

## Data Sources

### Real-Time Prices — Binance WebSocket
```
wss://stream.binance.com:9443/ws/{symbol}@trade
```
**Push connection** — Binance sends every trade tick in real time. No polling, no rate limits, no cost. Latency: ~10ms.

| Stream | Asset |
|--------|-------|
| `btcusdt@trade` | Bitcoin |
| `ethusdt@trade` | Ethereum |
| `solusdt@trade` | Solana |
| `xrpusdt@trade` | XRP |

### Market Probabilities — Polymarket Gamma API
```
GET https://gamma-api.polymarket.com/markets
GET https://gamma-api.polymarket.com/markets/{conditionId}
```
The bot searches for active markets like "Bitcoin Up or Down — 3PM ET" and reads the current YES price (implied market probability). Refreshed every 15 seconds.

### News — 6 Sources in Rotation

One source called per 60-second cycle to stay within free plan limits:

| Source | Endpoint | Interval | Key Required |
|--------|----------|----------|-------------|
| CoinTelegraph | RSS `cointelegraph.com/rss` | 3 min | No |
| CoinDesk | RSS `coindesk.com/.../rss` | 3 min | No |
| Decrypt | RSS `decrypt.co/feed` | 3 min | No |
| Finnhub | REST `/api/v1/news?category=crypto,general` | 5 min | Free |
| Blockchain.info | REST `/unconfirmed-transactions` | 5 min | No |
| NewsAPI | REST `/v2/everything?q=bitcoin` | 10 min | Free |

Each headline is MD5-deduplicated, classified as HIGH/LOW impact, and injected into active strategies.

### On-Chain Whale Detection — Blockchain.info
```
GET https://blockchain.info/unconfirmed-transactions?format=json
```
Filters transactions ≥ 10 BTC in the mempool. Classifies by pattern:
- Many inputs → 1 output = consolidation (bullish signal)
- 1 input → many outputs = distribution (likely exchange deposit, bearish)

---

## Decision Engine

### Step 1 — Price Gap Detection

```
momentum_60s = (price_now - price_60s_ago) / price_60s_ago

implied_prob = 0.5 + momentum_60s × sensitivity
  BTC/ETH/SOL:  sensitivity = 20  →  +1% move = 70% implied prob
  XRP:          sensitivity = 30  →  +1% move = 80% implied prob

gap = implied_prob - polymarket_price
```

Threshold: `|gap| > 6%` (covers the typical 2–4% Polymarket spread, leaving 2–4% real edge).

### Step 2 — Logic Arbitrage (fires before price moves)

When a fresh headline arrives (≤15 min old):
1. Checks against **18 macro correlation rules** (DXY, Fed, ETF, XRP SEC verdict, etc.)
2. On match → sends full context to Gemini
3. Gemini estimates the logical probability given the event
4. If `|logical - market| > 10%` → trade signal fires **even with zero price movement**

### Step 3 — Signal Confluence (contradiction filter)

```python
calculate_final_score(gap, ai_analysis, market_prob) → ConfluenceResult

Rules:
  CRITICO + contradiction  → BLOCKED  (signals cancel out)
  CRITICO + same direction → BUY_CRITICO  (overrides 6% threshold)
  ALTO    + contradiction  → BLOCKED
  Both agree               → BUY_REINFORCED  (reinforced, larger Kelly)
  Price gap only           → BUY
```

Every decision is logged with its reason:
```
[SIGNAL BTC-STRAT 16:07:14] Gap: +6.00% | AI Bias: Bullish [ALTO] | Action: BUY_REINFORCED
[SIGNAL BTC-STRAT 16:12:03] Gap: +3.00% | AI Bias: Bearish [CRITICO] | Action: BLOCKED
```

### Step 4 — Kelly Criterion Sizing

```
f* = (p × b - q) / b          # full Kelly
f  = f* × 0.5                 # half-Kelly (safer)
f  = min(f, 0.25)             # hard cap: max 25% per trade

Global cap: all open positions ≤ 20% of bankroll
  CRITICO events: full remaining window
  Others:         50% of remaining (reserves for CRITICO)
```

Example at $1,000 bankroll:
- Global limit: $200 max committed
- $150 committed → $50 available
- BAJO signal → max $25 bet
- CRITICO signal → max $50 bet (full window)
- $200 committed → all signals blocked

### Step 5 — Trade Execution — Polymarket CLOB API

```python
ClobClient.create_market_order(
    token_id=market.token_id,   # YES or NO side
    amount=kelly_bet_usdc,      # sized by Kelly
)
```

Executes on Polygon blockchain. In paper mode, records to `logs/trades.jsonl` with no capital at risk.

---

## Decision Engine — Validated Scenarios

7 simulated scenarios run against the live Groq and Gemini APIs with controlled price
and news inputs. Not mock outputs — real model responses.

| Scenario | Inputs | Bot Decision | AI Response |
|----------|--------|-------------|-------------|
| **BTC spike + rate cut** | +2.17% momentum, Fed dovish news | **BUY_REINFORCED** | Gemini: ALTO bullish, gap 43% |
| **BTC spike + exchange hack** | +2.17% momentum, hack news | **BLOCKED** | Gemini: ALTO bearish, contradicts gap |
| **Tiny move + ETF approved** | +0.025% momentum (gap < 6%), ETF approval | **BUY_CRITICO** | Gemini: CRITICO, threshold overridden |
| **XRP flat + SEC ruling** | No price move, "Ripple wins SEC case" | **Logic arb YES** | XRP_SEC_WIN matched, logical gap +20% |
| **Capital exhausted** | $200 committed (20% bankroll cap full) | **No trade** | Kelly = 0, even CRITICO blocked |
| **Stale news (30 min)** | FED_RATE_CUT article 30 min old | **Skipped** | Age check: 30 > 15 min max |
| **Kill switch** | 5% daily loss already hit | **All blocked** | RiskManager.can_trade() = False |

**15/15 checks passed.** Simulated paper trades:

| Trade | Bet | Bot's prob | Expected profit |
|-------|-----|-----------|----------------|
| A — BTC spike + rate cut | $100 | 69% | +$38 |
| C — ETF CRITICO | $200 | 73% | +$92 |
| D — XRP SEC win | $100 | 70% | +$40 |
| **Total** | **$400** | | **+$170** |

Expected profit formula: `bet × (2 × estimated_prob − 1)`.
Becomes real P&L only when markets resolve on Polymarket.

---

## Full Trade Walkthrough

```
1. Binance WebSocket → BTC tick $80,716 → +0.007% in 60s

2. gap_detector.py:
   implied_prob = 0.5 + 0.007 × 20 = 0.64
   gap = 0.64 - 0.50 = +14%  >  6% threshold ✓

3. news_monitor.py has pending headline:
   "Fed cuts rates 50bps" [Finnhub, 3min old]

4. Groq in 200ms:
   estimated_prob = 0.68, direction = YES, confidence = 0.72

5. Gemini in 800ms (FED_RATE_CUT correlation matched):
   logical_prob = 0.73, impact = CRITICO, confirmed = true

6. Signal confluence:
   gap=YES + AI=YES + CRITICO → BUY_CRITICO
   final_prob = 0.71, confidence = 0.85

7. Kelly sizing:
   f* = (0.71×1.0 - 0.29) / 1.0 = 0.42
   f  = 0.42 × 0.5 = 0.21
   bet = $100 USDC

8. executor.py → [PAPER] YES $100 USDC | logged to trades.jsonl

9. dashboard.py → status.json updated, chart shows ● YES entry point
```

---

## Macro Correlation Map (18 Rules)

**General crypto (applies to BTC/ETH/SOL/XRP):**

| Key | Trigger | Bias |
|-----|---------|------|
| `FED_RATE_CUT` | Dovish Fed / rate cut | +12% |
| `FED_RATE_HIKE` | Hawkish Fed / rate hike | -10% |
| `ETF_APPROVAL` | Spot ETF approved | +15% |
| `ETF_REJECTION` | Spot ETF rejected | -15% |
| `DXY_DOWN` | Dollar weakens | +8% |
| `DXY_UP` | Dollar strengthens | -8% |
| `REGULATORY_POSITIVE` | Legal tender, strategic reserve | +10% |
| `REGULATORY_NEGATIVE` | SEC lawsuit, crypto ban | -12% |
| `INFLATION_HEDGE` | Hot CPI print | +5% |
| `RISK_OFF` | Recession, market crash | -8% |
| `EXCHANGE_HACK` | Exchange breached | -10% |
| `WHALE_ACCUMULATION` | Large BTC consolidation in mempool | +7% |
| `WHALE_EXCHANGE_DEPOSIT` | Large BTC moving to exchange | -6% |

**XRP-specific:**

| Key | Trigger | Bias |
|-----|---------|------|
| `XRP_SEC_WIN` | Ripple wins SEC case | +20% |
| `XRP_SEC_LOSE` | Ripple loses SEC case | -20% |
| `XRP_ADOPTION` | Bank or institution adopts XRP | +12% |
| `XRP_LISTING` | XRP relisted or ETF approved | +10% |
| `XRP_RIPPLE_NEGATIVE` | Ripple hack, ban, scandal | -12% |

---

## Dashboard — `http://localhost:5000`

Flask server + Chart.js. Auto-refreshes every 3 seconds.

```
┌──────────────────────────────────────────────────────────────────┐
│ ● Polymarket Bot   Uptime: 00:04:17          Updated 3s ago     │
├─────────────────────────────┬────────────────────────────────────┤
│ BANKROLL $1,000             │ SIGNAL BREAKDOWN                  │
│ ████░░░░  14.5% committed  │  Trades  Gemini  Reinforced        │
│ Committed $29 / Limit $200  │    4      3/4      2/4            │
├────────┬───────┬─────┬──────┴─────┬──────────────────────────────┤
│MACRO   │BTC    │ETH  │SOL         │XRP                           │
│fed,cpi │$80,700│$2284│$95 +0.042% │$2.41 +0.031%                │
├────────┴───────┴─────┴────────────┴──────────────────────────────┤
│ PROBABILITY CHART  (solid=market, dashed=implied, ●=trades)     │
│ 75%┤          ╭────╮                                            │
│ 50%┼──────────╯    ╰──── ─ ─ ─ ─ ─  ●YES $100                 │
├──────────────────────────────────────────────────────────────────┤
│ RECENT TRADES                                                    │
│ 16:07 [BTC-STRAT] YES $100  gap=+6%  65%  [BUY_REINFORCED]     │
├──────────────────────────────────────────────────────────────────┤
│ NEWS FEED  [ALL] [⚡HIGH] [LOW]         Page 1/17  ← Prev Next→ │
│ 16:21 [HIGH][Finnhub] Fed cuts rates 50bps dovish...  2.3min   │
│ 16:18 [LOW] [CoinTelegraph] Bitcoin bull-bear cycle turns...    │
└──────────────────────────────────────────────────────────────────┘
```

### Log Files

| File | Contents |
|------|---------|
| `logs/trades.jsonl` | Every trade with full JSON — for performance analysis |
| `logs/prob_history.jsonl` | Probability snapshots every 5s — feeds the chart |
| `logs/news_history.jsonl` | All injected headlines — feeds the news feed |
| `logs/status.json` | Current bot state — rewritten every 5s by the bot |

---

## Operating Cost — $0/month

All APIs are free tier:

| Service | Free limit | Current usage |
|---------|-----------|--------------|
| Groq | 14,400 req/day | ~20–50/day (only fires on gap) |
| Gemini 2.5 Flash | Generous quota | ~10–20/day |
| Finnhub | 60 req/min | 12 req/hour |
| NewsAPI | 100 req/day | 48 req/8h |
| Binance WebSocket | Unlimited | 4 persistent connections |
| Polymarket Gamma API | Public | ~960 req/8h |
| Blockchain.info | Public | 96 req/8h |

---

## Risk Controls

| Control | Value |
|---------|-------|
| Price gap threshold | 6% (covers Polymarket spread of 2–4%) |
| Logic arb threshold | 10% |
| Daily loss kill switch | -5% of bankroll |
| Global capital cap | 20% committed across all strategies |
| CRITICO priority | Full remaining window |
| Contradiction block | Auto-blocked when ALTO/CRITICO contradicts gap |
| Max open positions | 6 |
| Half-Kelly | 0.5× mathematically optimal |
| Hard cap per trade | 25% of bankroll |
| News freshness | Skip articles older than 15 min |
| WebSocket resilience | Auto-reconnect with 5s→60s exponential backoff |

---

## Current Status

Running in **paper trade mode** — all trades simulated, zero capital at risk, full audit trail in `logs/trades.jsonl`.

**Path to live trading:**
1. Paper trade 7+ days during US market hours (2PM–10PM ET)
2. Review win rate, average edge, CRITICO accuracy, reinforced vs blocked ratio
3. Deposit USDC on Polygon wallet
4. Set `LIVE_TRADING=true` in `.env`

---

## What Makes It Different

| Feature | Typical crypto bots | This bot |
|---------|-------------------|----------|
| Assets | 1 | BTC + ETH + SOL + XRP + macro |
| Signal sources | Price only | Price + macro news + on-chain whale data |
| AI reasoning | None or basic sentiment | Gemini with 18-rule correlation map |
| Contradiction filter | No | Auto-blocks conflicting signals |
| CRITICO override | No | Ignores price threshold on critical macro events |
| Logic arbitrage | No | Bets before price reacts to news |
| Global capital cap | No | 20% total across all strategies |
| Gap threshold | Fixed arbitrary % | 6% — calibrated to Polymarket's actual spread |
| Monitoring | Terminal only | Real-time web dashboard with probability chart |
| Running cost | Exchange fees | $0 — all APIs free |

---

*Python · Groq · Gemini 2.5 Flash · Polymarket CLOB API · Binance WebSocket · Flask · Chart.js · blockchain.info · Finnhub · NewsAPI · Polygon blockchain*

*Windows 11 · Python · May 2026*

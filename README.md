# Polymarket Algorithmic Trading Bot

Automated trading system for Polymarket binary prediction markets. Core strategy targets **BTC Up or Down — 5-minute** markets using real-time price divergence between Binance and Chainlink oracle feeds.

Live analytics dashboard at `http://localhost:5000`.

---

## How It Works

The bot exploits temporary mispricing between Polymarket's implied probability and what Binance's live BTC price implies should be the true probability for each 5-minute window.

```
Binance WebSocket (BTC real-time tick feed)
        +
Chainlink Oracle (BTC/USD on-chain price)
        ↓
Gap = Binance implied prob − Polymarket price

  YES trade: gap > +15%  (Polymarket underpricing UP)
  NO  trade: gap < −10%  (Polymarket underpricing DOWN)
        ↓
Entry triggers (any one):
  ORACLE   — Chainlink round advances (new on-chain price confirmed)
  GAP_OB   — gap ≥ 15% AND order book imbalance ≥ 40%
  BN_FRESH — Binance price divergence accelerating
        ↓
executor.py → FOK limit order on Polymarket CLOB (Polygon)
           → GTC sell at +20% TP immediately after fill
        ↓
position_manager.py → monitors TP fills, releases capital
        ↓
dashboard.py → real-time web dashboard (Flask, auto-refresh 3s)
```

---

## Architecture

```
polymarket bot/
├── src/
│   ├── gap_detector.py              # Main orchestrator (asyncio)
│   ├── executor.py                  # CLOB order placement (FOK buy + GTC TP sell)
│   ├── kelly.py                     # Capital management + global position cap
│   ├── position_manager.py          # TP/SL monitoring, position lifecycle
│   ├── chainlink_prices.py          # On-chain Chainlink BTC/USD oracle reader
│   ├── news_monitor.py              # Multi-source news daemon (6 sources)
│   ├── analyzer.py                  # Groq + Gemini signal fusion
│   ├── daily_report.py              # End-of-day P&L report generator
│   ├── post_mortem.py               # Trade analysis utilities
│   └── strategies/
│       ├── btc_5min_strategy.py     # Primary strategy (BTC 5-min markets)
│       ├── crypto_strategy.py       # BTC/ETH/SOL momentum strategy
│       ├── macro_strategy.py        # FED/CPI/GDP macro event strategy
│       └── sports_strategy.py       # Sports markets (disabled)
├── dashboard.py                     # Web dashboard
├── tests/                           # Unit and integration tests
├── scripts/                         # Utility scripts
├── .env.example                     # Environment variable template
├── start_bot.bat / stop_bot.bat     # Windows task scheduler scripts
└── README.md
```

---

## BTC 5-Min Strategy — Signal Logic

### Gap Calculation

```
implied_prob  = f(momentum_30s, ob_imbalance, candle_signal, chainlink_signal)
gap           = implied_prob − polymarket_price

Entry allowed when:
  YES: gap ≥ +15%  AND token price in [0.35, 0.55]
  NO:  gap ≤ −10%  AND token price in [0.35, 0.55]
                   AND 30s momentum NOT rising (momentum filter)
```

### Order Execution

- **Buy**: FOK limit order at best CLOB ask, rounded up to tick
- **Fallback**: IOC if FOK fails due to thin liquidity (partial fill accepted)
- **TP Sell**: GTC limit order at `fill_price × 1.20` placed immediately after buy
- **Min shares**: 5 (CLOB minimum sell size — enforced on buy so TP can always be placed)

### Risk Controls

| Parameter | Value |
|-----------|-------|
| Fixed bet size | $1.00 |
| Token price band | 0.35 – 0.55 |
| Take profit | +20% |
| Stop loss | −15% |
| Max spread | 0.10 |
| YES min gap | 15% |
| NO min gap | 10% |
| NO momentum block | 30s mom > 0.05% (BTC rising → skip NO) |
| Session stop | −15% daily loss |
| Market window | 30s – 180s remaining |

---

## Setup

### Requirements

- Python 3.10+
- Windows 10/11 (bat scripts) or any OS (run directly)
- Polymarket account with USDC on Polygon

### Install

```bat
python -m venv venv
venv\Scripts\pip install py-clob-client-v2 websockets python-dotenv requests groq google-genai feedparser flask web3
```

### Environment Variables

Copy `.env.example` to `.env` and fill in your keys:

```bat
copy .env.example .env
```

| Variable | Source | Free |
|----------|--------|------|
| `GROQ_API_KEY` | console.groq.com | Yes |
| `GEMINI_API_KEY` | aistudio.google.com | Yes |
| `FINNHUB_API_KEY` | finnhub.io | Yes |
| `NEWSAPI_KEY` | newsapi.org | Yes (100 req/day) |
| `POLYMARKET_*` | polymarket.com → API keys | Yes |

### Generate Polymarket CLOB Keys (one time)

```bat
venv\Scripts\python scripts/generate_keys.py
```

---

## Running

### Terminal 1 — Bot

```bat
venv\Scripts\python src/gap_detector.py
```

### Terminal 2 — Dashboard

```bat
venv\Scripts\python dashboard.py
```

Open **http://localhost:5000**

### Automatic (Windows Task Scheduler)

- `start_bot.bat` — start at market open
- `stop_bot.bat` — stop at market close

---

## Dashboard

Real-time analytics updated every 3 seconds:

- **BTC Price Panel** — Oracle, Chainlink, Binance, CL Strike, 30s momentum
- **Active Market** — current window, time remaining, progress bar
- **Current Signal** — gap, direction, COOLDOWN/HOLD/TRADE status
- **Signal Components** — Poly prob, implied prob, gap, OB imbalance, candle signal
- **P&L Summary** — total PnL, win rate, wins/losses, avg R:R
- **Signal Breakdown** — win rate by direction and gap tier
- **Last Signal Decision** — time, action, reason, market, gap, Poly/Implied
- **BTC 5-Min Trades** — live trade history with PnL
- **Decision Log** — full signal audit trail
- **Error Log** — tagged errors by strategy

---

## Paper vs Live Trading

```env
LIVE_TRADING=false   # Paper: logs to logs/trades.jsonl, no real money
LIVE_TRADING=true    # Live: real orders on Polygon via Polymarket CLOB
```

Recommended: run paper mode for at least 30 trades before enabling live.

---

## Key Dependencies

| Package | Purpose |
|---------|---------|
| `py-clob-client-v2` | Polymarket CLOB API (order placement, order book) |
| `websockets` | Binance real-time tick feed |
| `web3` | Chainlink oracle on-chain reads |
| `flask` | Dashboard web server |
| `groq` | Fast LLM inference (news signal fusion) |
| `google-genai` | Gemini (macro reasoning) |
| `python-dotenv` | Environment variable management |

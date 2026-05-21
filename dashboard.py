"""
Polymarket Bot Dashboard.
Reads logs/status.json (written by the bot every 5s) and logs/trades.jsonl.

Run while the bot is running:
    venv/Scripts/pip install flask
    venv/Scripts/python dashboard.py
Then open: http://localhost:5000
"""

import json
import os
import sys
from datetime import datetime, timezone
from flask import Flask, jsonify, render_template_string, request

# Expone src/ para imports desde rutas API (e.g. executor._get_clob_client)
_SRC_PATH = os.path.join(os.path.dirname(__file__), "src")
if _SRC_PATH not in sys.path:
    sys.path.insert(0, _SRC_PATH)

app = Flask(__name__)

# ── HTML template ─────────────────────────────────────────────────────────────

HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Polymarket Bot</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: #0d1117;
      color: #e6edf3;
      font-family: 'Segoe UI', system-ui, sans-serif;
      font-size: 15px;
      padding: 20px;
      line-height: 1.4;
    }

    /* ── Header ── */
    .header {
      display: flex;
      align-items: center;
      gap: 14px;
      padding: 16px 22px;
      background: #161b22;
      border: 1px solid #30363d;
      border-radius: 10px;
      margin-bottom: 16px;
    }
    .dot {
      width: 13px; height: 13px;
      border-radius: 50%;
      background: #3fb950;
      flex-shrink: 0;
      box-shadow: 0 0 8px #3fb950aa;
    }
    .dot.pulse { animation: pulse 2s infinite; }
    .dot.offline { background: #f85149; box-shadow: 0 0 8px #f85149aa; animation: none; }
    @keyframes pulse { 0%,100%{opacity:1;box-shadow:0 0 8px #3fb950aa} 50%{opacity:.5;box-shadow:none} }
    .header-title { font-size: 22px; font-weight: 700; letter-spacing: .3px; }
    .header-uptime { font-size: 15px; color: #b1bac4; }
    .header-nav { margin-left: 20px; display: flex; gap: 15px; }
    .nav-link { color: #58a6ff; text-decoration: none; font-size: 14px; font-weight: 600; }
    .nav-link:hover { text-decoration: underline; }
    .header-update { margin-left: auto; font-size: 13px; color: #8b949e; }

    /* ── Offline banner ── */
    .offline-banner {
      background: #2c0d0d;
      border: 1px solid #f85149;
      padding: 12px 20px;
      border-radius: 8px;
      color: #f85149;
      font-size: 15px;
      font-weight: 600;
      text-align: center;
      margin-bottom: 16px;
      display: none;
    }

    /* ── Cards ── */
    .card {
      background: #161b22;
      border: 1px solid #30363d;
      border-radius: 10px;
      padding: 20px;
    }
    .card-title {
      font-size: 11px;
      font-weight: 700;
      color: #e6edf3;
      text-transform: uppercase;
      letter-spacing: 1.2px;
      margin-bottom: 14px;
    }

    /* ── Top row: Bankroll + Signal breakdown ── */
    .top-row {
      display: grid;
      grid-template-columns: 1fr 340px;
      gap: 16px;
      margin-bottom: 16px;
    }
    .bankroll-amount { font-size: 36px; font-weight: 700; color: #3fb950; margin-bottom: 4px; }
    .bankroll-pct { font-size: 15px; color: #c9d1d9; margin-bottom: 14px; }
    .bar-bg { background: #21262d; border-radius: 6px; height: 14px; overflow: hidden; margin-bottom: 10px; }
    .bar-fill { height: 100%; border-radius: 6px; transition: width .6s, background .6s; }
    .bar-labels {
      display: flex;
      justify-content: space-between;
      font-size: 14px;
    }
    .bar-labels span { display: flex; flex-direction: column; gap: 2px; }
    .bar-labels .lbl { font-size: 11px; color: #c9d1d9; text-transform: uppercase; letter-spacing: .5px; }
    .bar-labels .val { font-size: 16px; font-weight: 600; }

    /* Signal breakdown grid */
    .sig-grid {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 10px;
    }
    .sig-cell {
      background: #0d1117;
      border-radius: 8px;
      padding: 12px 10px;
      text-align: center;
    }
    .sig-cell .s-label { font-size: 11px; color: #c9d1d9; text-transform: uppercase; letter-spacing: .5px; margin-bottom: 6px; }
    .sig-cell .s-value { font-size: 22px; font-weight: 700; }

    /* ── Strategy cards ── */
    .strat-grid {
      display: grid;
      grid-template-columns: repeat(5, 1fr);
      gap: 12px;
      margin-bottom: 16px;
    }
    @media (max-width: 1100px) { .strat-grid { grid-template-columns: repeat(3, 1fr); } }
    @media (max-width: 700px)  { .strat-grid { grid-template-columns: repeat(2, 1fr); } }

    .strat-card {
      background: #161b22;
      border: 1px solid #30363d;
      border-radius: 10px;
      padding: 16px;
    }
    .strat-tag {
      font-size: 11px;
      font-weight: 700;
      color: #58a6ff;
      letter-spacing: .8px;
      text-transform: uppercase;
      margin-bottom: 10px;
    }
    .strat-price { font-size: 24px; font-weight: 700; margin-bottom: 6px; }
    .strat-line {
      font-size: 13px;
      color: #c9d1d9;
      margin-bottom: 3px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    /* ── Trades table ── */
    .trades-card { margin-bottom: 16px; }
    table { width: 100%; border-collapse: collapse; font-size: 14px; }
    th {
      text-align: left;
      padding: 10px 12px;
      color: #c9d1d9;
      border-bottom: 1px solid #21262d;
      font-weight: 600;
      font-size: 12px;
      text-transform: uppercase;
      letter-spacing: .5px;
    }
    td { padding: 9px 12px; border-bottom: 1px solid #1c2128; vertical-align: middle; }
    tr:hover td { background: #1c2128; }
    .no-trades { text-align: center; padding: 32px; color: #8b949e; font-size: 15px; }

    /* ── Badges ── */
    .badge {
      display: inline-block;
      padding: 3px 10px;
      border-radius: 4px;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: .3px;
    }
    .b-green  { background: #0d2c0d; color: #3fb950; border: 1px solid #1f4d1f; }
    .b-gold   { background: #2c200a; color: #e3b341; border: 1px solid #4a3a10; }
    .b-red    { background: #2c0d0d; color: #f85149; border: 1px solid #4a1c1c; }
    .b-blue   { background: #0d1f2c; color: #79c0ff; border: 1px solid #1a3a50; }
    .b-gray   { background: #1c2128; color: #8b949e; border: 1px solid #30363d; }
    .b-tag    { background: #1c2128; color: #58a6ff; border: 1px solid #1f3a5f; }

    /* ── News ── */
    .news-row { display: flex; gap: 28px; flex-wrap: wrap; font-size: 15px; margin-bottom: 12px; }
    .news-row .lbl { color: #c9d1d9; margin-right: 4px; }

    /* ── Post Mortem ── */
    .report-card { border-left: 4px solid #a371f7; background: #1c152d55 !important; }
    .report-directive { background: #38235c; padding: 10px; border-radius: 6px; margin: 8px 0; border: 1px solid #a371f755; color: #d4bbff; font-size: 13px; }
    .btn-audit { background: #a371f7; border: none; color: white; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-weight: bold; font-size: 13px; transition: 0.2s; }
    .btn-audit:hover { background: #b38df9; transform: translateY(-1px); }
    .btn-audit:disabled { background: #30363d; cursor: not-allowed; }
    .pill {
      display: inline-block;
      background: #0d1f2c;
      color: #79c0ff;
      padding: 3px 12px;
      border-radius: 20px;
      font-size: 13px;
      margin: 2px 3px 2px 0;
      border: 1px solid #1a3a50;
    }
    .pg-btn {
      background: #21262d;
      border: 1px solid #30363d;
      color: #e6edf3;
      padding: 6px 14px;
      border-radius: 6px;
      font-size: 13px;
      cursor: pointer;
      transition: background .15s;
    }
    .pg-btn:hover:not(:disabled) { background: #30363d; }
    .pg-btn:disabled { opacity: .4; cursor: default; }
    .active-filter { background: #1f3a5f !important; color: #79c0ff !important; border-color: #1a3a50 !important; }
    #filter-high.active-filter { background: #2c200a !important; color: #e3b341 !important; border-color: #4a3a10 !important; }
    #filter-low.active-filter  { background: #1c2128 !important; color: #8b949e !important; border-color: #30363d !important; }
    .news-item {
      display: flex;
      gap: 12px;
      align-items: flex-start;
      padding: 10px 0;
      border-bottom: 1px solid #1c2128;
    }
    .news-item:last-child { border-bottom: none; }
    .news-time { font-size: 12px; color: #8b949e; white-space: nowrap; min-width: 58px; padding-top: 2px; }
    .news-title { font-size: 14px; line-height: 1.5; flex: 1; }
    .news-title a { color: #e6edf3; text-decoration: none; }
    .news-title a:hover { color: #79c0ff; }

    /* ── Utility colors ── */
    .green  { color: #3fb950; }
    .red    { color: #f85149; }
    .yellow { color: #e3b341; }
    .blue   { color: #79c0ff; }
    .gray   { color: #8b949e; }
    .bold   { font-weight: 700; }
  </style>
</head>
<body>

<div class="offline-banner" id="offline-banner">⚠ Bot offline — status file is stale or missing</div>
<div class="offline-banner" id="reconnecting-banner" style="display:none; background:#1a1400; border-color:#e3b341; color:#e3b341;">⟳ Bot reconectando — network error o API saturada, retrying...</div>

<!-- Header -->
<div class="header">
  <div class="dot pulse" id="status-dot"></div>
  <span class="header-title">Polymarket Bot v2</span>
  <span class="header-nav">
    <a href="/" class="nav-link" style="color: #e6edf3; border-bottom: 2px solid #58a6ff;">Dashboard</a>
    <a href="/news" class="nav-link">News Hub 🗞️</a>
    <a href="/intelligence" class="nav-link">Intelligence Hub 🧠</a>
    <a href="/btc5min" class="nav-link">BTC 5-Min ⚡</a>
    <a href="/markets" class="nav-link">Markets 🎯</a>
    <a href="/trades" class="nav-link">Trades 📊</a>
    <a href="/history" class="nav-link">History 📅</a>
    <a href="/errors" class="nav-link">Error Log 🔴</a>
    <a href="/logs" class="nav-link">Decision Log 📋</a>
  </span>
  <span class="header-uptime" id="uptime">—</span>
  <span class="header-update" id="last-update">—</span>
</div>

<!-- Bankroll + Signal breakdown -->
<div class="top-row">
  <div class="card">
    <div class="card-title">Bankroll</div>
    <div class="bankroll-amount" id="bankroll">$—</div>
    <div class="bankroll-pct" id="committed-pct">—</div>
    <div class="bar-bg"><div class="bar-fill" id="bankroll-bar" style="width:0%"></div></div>
    <div class="bar-labels">
      <span><span class="lbl">Committed</span><span class="val yellow" id="committed">$0</span></span>
      <span style="text-align:center"><span class="lbl">Limit (20%)</span><span class="val" id="global-limit">$0</span></span>
      <span style="text-align:right"><span class="lbl">Available</span><span class="val green" id="available">$0</span></span>
    </div>
  </div>
  <div class="card">
    <div class="card-title">Signal Breakdown</div>
    <div class="sig-grid">
      <div class="sig-cell"><div class="s-label">Trades</div><div class="s-value" id="trades-today">0</div></div>
      <div class="sig-cell"><div class="s-label">Gemini</div><div class="s-value blue" id="gemini-count">0/0</div></div>
      <div class="sig-cell"><div class="s-label">Reinforced</div><div class="s-value green" id="reinforced-count">0/0</div></div>
      <div class="sig-cell"><div class="s-label">CRITICO</div><div class="s-value yellow" id="critico-count">0/0</div></div>
      <div class="sig-cell"><div class="s-label">Logic Arb</div><div class="s-value blue" id="logic-count">0/0</div></div>
      <div class="sig-cell"><div class="s-label">Gaps</div><div class="s-value" id="gaps-found">0/0</div></div>
    </div>
  </div>
</div>

<!-- Strategy cards -->
<div class="strat-grid">
  <div class="strat-card" id="card-MACRO-STRAT"><div class="strat-tag">MACRO-STRAT</div><div class="strat-line gray">loading...</div></div>
  <div class="strat-card" id="card-BTC-STRAT"><div class="strat-tag">BTC-STRAT</div><div class="strat-line gray">loading...</div></div>
  <div class="strat-card" id="card-ETH-STRAT"><div class="strat-tag">ETH-STRAT</div><div class="strat-line gray">loading...</div></div>
  <div class="strat-card" id="card-SOL-STRAT"><div class="strat-tag">SOL-STRAT</div><div class="strat-line gray">loading...</div></div>
  <div class="strat-card" id="card-XRP-STRAT"><div class="strat-tag" style="color:#f0883e">XRP-STRAT</div><div class="strat-line gray">loading...</div></div>
  <!-- SPORTS-STRAT hidden until live match data feed is configured -->
</div>

<!-- Probability chart -->
<div class="card" style="margin-bottom:16px">
  <!-- Strategy toggles -->
  <div class="card" style="margin-bottom:16px; border-left:3px solid #58a6ff;">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
      <div class="card-title" style="margin:0">Strategies</div>
      <span style="font-size:12px;color:#8b949e">Click to enable/disable</span>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;" id="strat-toggles">
      <span style="color:#8b949e;font-size:13px">Loading...</span>
    </div>
  </div>

  <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px;">
    <div class="card-title" style="margin-bottom:0">Probability Chart</div>
    <div style="display:flex;gap:6px;align-items:center">
      <button class="pg-btn filter-btn active-filter" id="cr-5"  onclick="setChartRange(5)">5M</button>
      <button class="pg-btn filter-btn" id="cr-10" onclick="setChartRange(10)">10M</button>
      <button class="pg-btn filter-btn" id="cr-30" onclick="setChartRange(30)">30M</button>
      <button class="pg-btn filter-btn" id="cr-0"  onclick="setChartRange(0)">ALL</button>
      <button class="pg-btn" onclick="forceRefreshChart()" style="font-size:12px;margin-left:4px">↺ Refresh</button>
      <button class="pg-btn" onclick="toggleAudit()" style="font-size:12px;">View Audit</button>
    </div>
  </div>
  <div style="position:relative;height:260px">
    <canvas id="prob-chart"></canvas>
  </div>
  <div style="display:flex;gap:20px;flex-wrap:wrap;margin-top:12px;font-size:13px" id="chart-legend"></div>
</div>

<!-- Audit Log Section -->
<div class="card" id="audit-section" style="display:none; margin-bottom:16px;">
  <div class="card-title">Signal Audit Log (Last 100 Gaps > 4%)</div>
  <div style="max-height: 400px; overflow-y: auto;">
    <table>
      <thead>
        <tr>
          <th>Time</th><th>Tag</th><th>Market</th><th>Gap</th><th>Prob</th><th>AI Bias</th><th>Action</th><th>Reason</th>
        </tr>
      </thead>
      <tbody id="audit-body">
        <tr><td colspan="8" class="no-trades">Loading audit logs...</td></tr>
      </tbody>
    </table>
  </div>
</div>

<!-- Open Positions -->
<div class="card trades-card">
  <div class="card-title">Open Positions (Take-Profit / Stop-Loss)</div>
  <table>
    <thead>
      <tr>
        <th>ID</th><th>Market</th><th>Side</th><th>Shares</th><th>Buy Price</th><th>Current VWAP</th><th>PNL %</th>
      </tr>
    </thead>
    <tbody id="positions-body">
      <tr><td colspan="7" class="no-trades">No open positions</td></tr>
    </tbody>
  </table>
</div>

<!-- Recent trades -->
<div class="card trades-card">
  <div class="card-title">Recent Trades</div>
  <table>
    <thead>
      <tr>
        <th>Time</th><th>Strategy</th><th>Side</th>
        <th>Amount</th><th>Gap</th><th>Prob</th><th>Action</th><th>Market</th>
      </tr>
    </thead>
    <tbody id="trades-body">
      <tr><td colspan="8" class="no-trades">No trades yet — waiting for markets...</td></tr>
    </tbody>
  </table>
</div>

<!-- News monitor summary -->
<div class="card" style="margin-bottom:16px">
  <div class="card-title">News Monitor</div>
  <div class="news-row">
    <span><span class="lbl">Injected</span><span class="green bold" id="news-injected">0</span></span>
    <span><span class="lbl">Errors</span><span id="news-errors">0</span></span>
    <span><span class="lbl">Last poll</span><span class="blue" id="news-last">—</span></span>
  </div>
  <div id="news-sources-pills"></div>
</div>

<!-- Error log -->
<div class="card" style="margin-bottom:16px;border-left:3px solid #f85149" id="error-card">
  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px">
    <div class="card-title" style="margin-bottom:0;color:#f85149">Error Log <span id="error-count" style="font-size:12px;font-weight:400;color:#8b949e"></span></div>
    <button class="pg-btn" onclick="clearErrorView()" style="font-size:11px">Clear view</button>
  </div>
  <div id="error-body" style="font-size:12px;font-family:monospace;max-height:160px;overflow-y:auto">
    <span style="color:#8b949e">No errors logged.</span>
  </div>
</div>

<!-- News feed -->
<div class="card">
  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;flex-wrap:wrap;gap:10px">
    <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
      <div class="card-title" style="margin-bottom:0">News Feed <span class="gray" style="font-size:12px;font-weight:400" id="news-total"></span></div>
      <div style="display:flex;gap:6px">
        <button class="pg-btn filter-btn active-filter" id="filter-all"  onclick="setFilter('all')" title="Show all articles">ALL</button>
        <button class="pg-btn filter-btn" id="filter-fresh" onclick="setFilter('fresh')" title="Articles published less than 15 minutes ago">🟢 FRESH</button>
        <button class="pg-btn filter-btn" id="filter-high" onclick="setFilter('high')" title="ETF, SEC, Fed rate cut, hack, regulation, whale...">⚡ HIGH</button>
        <button class="pg-btn filter-btn" id="filter-low"  onclick="setFilter('low')"  title="General crypto/macro news without high-impact keywords">LOW</button>
      </div>
    </div>
    <div style="display:flex;align-items:center;gap:10px">
      <button class="pg-btn" onclick="newsPage(-1)" id="news-prev" disabled>&#8592; Prev</button>
      <span class="gray" style="font-size:13px" id="news-page-info">—</span>
      <button class="pg-btn" onclick="newsPage(+1)" id="news-next" disabled>Next &#8594;</button>
    </div>
  </div>
  <div id="news-feed-list">
    <div style="color:#484f58;text-align:center;padding:24px">No news yet — waiting for first poll cycle...</div>
  </div>
</div>

<script>
  function badge(action) {
    if (!action) return '<span class="badge b-gray">—</span>';
    if (action.includes('REINFORCED')) return `<span class="badge b-green">${action}</span>`;
    if (action.includes('CRITICO'))    return `<span class="badge b-gold">${action}</span>`;
    if (action.includes('BLOCKED'))    return `<span class="badge b-red">${action}</span>`;
    if (action.includes('LOGIC'))      return `<span class="badge b-blue">${action}</span>`;
    if (action.startsWith('BUY'))      return `<span class="badge b-green">${action}</span>`;
    if (action.startsWith('SELL'))     return `<span class="badge b-red">${action}</span>`;
    return `<span class="badge b-gray">${action}</span>`;
  }

  function renderStrat(tag, raw) {
    if (!raw || raw.includes('loading') || raw.includes('connecting')) {
      return `<div class="strat-line gray">${raw || 'loading...'}</div>`;
    }
    const idx = raw.indexOf('] ');
    const clean = idx >= 0 ? raw.slice(idx + 2) : raw;
    const parts = clean.split(' | ');

    // MACRO / SPORTS: no price
    if (tag === 'MACRO-STRAT' || tag === 'SPORTS-STRAT') {
      return parts.map(p => `<div class="strat-line">${p}</div>`).join('');
    }

    // Crypto: first part is "BTC $80,804"
    const pricePart = parts[0] || '—';
    const rest = parts.slice(1);

    // Color price by momentum
    const momPart = rest.find(p => p.includes('mom')) || '';
    const priceColor = momPart.includes('+') ? 'green' : momPart.includes('-') ? 'red' : '';

    return `<div class="strat-price ${priceColor}">${pricePart}</div>`
         + rest.map(p => `<div class="strat-line">${p}</div>`).join('');
  }

  async function refresh() {
    try {
      const res = await fetch('/api/status');
      const d = await res.json();
      const offline = d.error || d.stale;
      const reconnecting = offline && d.stale_reason === 'reconnecting';
      document.getElementById('offline-banner').style.display = (offline && !reconnecting) ? 'block' : 'none';
      document.getElementById('reconnecting-banner').style.display = reconnecting ? 'block' : 'none';
      document.getElementById('status-dot').className = 'dot' + (offline ? ' offline' : ' pulse');
      if (offline && !reconnecting) return;

      // Header
      document.getElementById('uptime').textContent = 'Uptime: ' + (d.uptime || '—');
      document.getElementById('last-update').textContent = 'Updated ' + (d.age_sec || '?') + 's ago';

      // Bankroll
      const fmt = v => '$' + (v || 0).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
      document.getElementById('bankroll').textContent = fmt(d.bankroll);
      const pct = d.global_limit > 0 ? d.committed / d.global_limit * 100 : 0;
      document.getElementById('committed-pct').textContent = pct.toFixed(1) + '% of global limit used';
      const bar = document.getElementById('bankroll-bar');
      bar.style.width = Math.min(pct, 100) + '%';
      bar.style.background = pct > 85 ? '#f85149' : pct > 60 ? '#e3b341' : '#3fb950';
      document.getElementById('committed').textContent = fmt(d.committed);
      document.getElementById('global-limit').textContent = fmt(d.global_limit);
      document.getElementById('available').textContent = fmt(d.available);

      // Signal stats
      const n = d.trades_today || 0;
      document.getElementById('trades-today').textContent = n + ' (Y=' + (d.yes_count || 0) + '/N=' + (d.no_count || 0) + ')';
      document.getElementById('gemini-count').textContent = (d.gemini_count || 0) + '/' + n;
      document.getElementById('reinforced-count').textContent = (d.reinforced_count || 0) + '/' + n;
      document.getElementById('critico-count').textContent = (d.critico_count || 0) + '/' + n;
      document.getElementById('logic-count').textContent = (d.logic_count || 0) + '/' + n;
      document.getElementById('gaps-found').textContent =
        (d.gaps_detected || 0) + '/' + ((d.gaps_detected || 0) + (d.gaps_skipped || 0));

      // Strategy cards
      const ORDER = ['MACRO-STRAT', 'BTC-STRAT', 'ETH-STRAT', 'SOL-STRAT', 'XRP-STRAT'];
      ORDER.forEach(tag => {
        const el = document.getElementById('card-' + tag);
        if (!el) return;
        const raw = (d.strategies || {})[tag] || '';
        el.innerHTML = `<div class="strat-tag">${tag}</div>` + renderStrat(tag, raw);
      });

      // Positions
      try {
        const posRes = await fetch('/api/positions');
        const positions = await posRes.json();
        const pBody = document.getElementById('positions-body');
        if (!positions || positions.length === 0) {
          pBody.innerHTML = '<tr><td colspan="7" class="no-trades">No open positions</td></tr>';
        } else {
          pBody.innerHTML = positions.map(p => {
            const current = p.current_price || p.buy_price;
            const pnl = p.pnl_pct || 0;
            const color = pnl > 0 ? '#3fb950' : pnl < 0 ? '#f85149' : '#8b949e';
            return `<tr>
              <td class="gray" style="font-size:12px">${p.id}</td>
              <td style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${p.market}</td>
              <td>${badge(p.side)}</td>
              <td>${p.shares.toFixed(2)}</td>
              <td>$${p.buy_price.toFixed(4)}</td>
              <td style="color:${color};font-weight:bold">$${current.toFixed(4)}</td>
              <td style="color:${color};font-weight:bold">${(pnl * 100).toFixed(2)}%</td>
            </tr>`;
          }).join('');
        }
      } catch (e) {
        console.error("Failed to load positions:", e);
      }

      // News
      const news = d.news || {};
      document.getElementById('news-injected').textContent = news.total_injected || 0;
      document.getElementById('news-errors').textContent = news.errors || 0;
      const src = news.last_source || '—';
      const ago = (news.source_last_called || {})[src] || '?';
      document.getElementById('news-last').textContent = src + ' (' + ago + ')';
      document.getElementById('news-sources-pills').innerHTML =
        (news.sources || []).map(s => `<span class="pill">${s}</span>`).join('');

      // Trades
      const trades = (d.last_trades || []).slice().reverse();
      const tbody = document.getElementById('trades-body');
      if (!trades.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="no-trades">No trades yet — waiting for markets...</td></tr>';
      } else {
        tbody.innerHTML = trades.map(t => {
          const gap = (t.gap || 0) * 100;
          const gapStr = (gap >= 0 ? '+' : '') + gap.toFixed(2) + '%';
          return `<tr>
            <td class="gray">${t.time || '—'}</td>
            <td><span class="badge b-tag">${t.tag || '?'}</span></td>
            <td class="${t.side === 'YES' ? 'green bold' : 'red bold'}">${t.side || '—'}</td>
            <td class="yellow bold">$${(t.bet || 0).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2})}</td>
            <td class="${gap >= 0 ? 'green' : 'red'} bold">${gapStr}</td>
            <td>${((t.prob || 0) * 100).toFixed(0)}%</td>
            <td>${badge(t.action)}</td>
            <td class="gray" style="font-size:13px">${(t.market || '').substring(0, 40)}</td>
          </tr>`;
        }).join('');
      }
    } catch(e) {
      document.getElementById('offline-banner').style.display = 'block';
      document.getElementById('status-dot').className = 'dot offline';
    }
  }

  async function runAudit() {
    const btn = document.getElementById('audit-btn');
    const content = document.getElementById('report-content');
    btn.disabled = true;
    btn.innerText = "Analyzing history with Gemini...";

    try {
      const res = await fetch('/api/post-mortem-trigger');
      const d = await res.json();
      renderReport(d);
    } catch (e) {
      content.innerHTML = `<p style="color:#f85149">Connection error with forensic engine</p>`;
    } finally {
      btn.disabled = false;
      btn.innerText = "Run Forensic Audit";
    }
  }

  function renderReport(d) {
    const content = document.getElementById('report-content');
    if (!d || d.error || Object.keys(d).length === 0) {
      content.innerHTML = `<p class="gray">No report generated yet or not enough trades. Click the button to start.</p>`;
      return;
    }
    const statusColor = d.overall_status === 'OK' ? '#3fb950' : d.overall_status === 'WARNING' ? '#d29922' : '#f85149';
    content.innerHTML = `
      <div style="margin-bottom:15px">
        <span style="background:${statusColor}; color:white; padding:4px 10px; border-radius:6px; font-weight:bold; font-size:12px">${d.overall_status}</span>
        <span class="gray" style="margin-left:12px; font-size:13px">Generated: ${new Date(d.generated_at).toLocaleString()}</span>
      </div>
      <p style="margin-bottom:18px; font-size:14px; line-height:1.6; color:#c9d1d9; border-left: 2px solid #30363d; padding-left: 15px;">\\${d.summary_analysis}</p>
      <div style="display:grid; grid-template-columns: 1fr 1fr; gap:24px;">
        <div>
          <strong style="color:#58a6ff; font-size:12px; text-transform:uppercase; letter-spacing:1px">Key Findings</strong>
          <ul style="margin-left:18px; margin-top:10px; font-size:13px; color:#8b949e">
            \\${d.key_findings.map(f => `<li style="margin-bottom:6px">\\${f}</li>`).join('')}
          </ul>
        </div>
        <div>
          <strong style="color:#3fb950; font-size:12px; text-transform:uppercase; letter-spacing:1px">Strategic Directives</strong>
          <div style="margin-top:10px">
            \\${d.strategic_directives.map(dir => `<div class="report-directive">\\${dir}</div>`).join('')}
          </div>
        </div>
      </div>
    `;
  }

  // ── Audit Log ──────────────────────────────────────────────────────────────
  let auditVisible = false;
  function toggleAudit() {
    auditVisible = !auditVisible;
    document.getElementById('audit-section').style.display = auditVisible ? 'block' : 'none';
    if (auditVisible) refreshAudit();
  }

  async function refreshAudit() {
    if (!auditVisible) return;
    try {
      const res = await fetch('/api/audit');
      const logs = await res.json();
      const tbody = document.getElementById('audit-body');
      if (!logs.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="no-trades">No audit logs yet...</td></tr>';
        return;
      }
      tbody.innerHTML = logs.slice().reverse().map(l => {
        let rowColor = '';
        if (l.action === 'BLOCKED') rowColor = 'background: rgba(248, 81, 73, 0.15);';
        else if (l.action === 'HOLD') rowColor = 'background: rgba(227, 179, 65, 0.15);';
        
        const gapStr = (l.gap * 100).toFixed(2) + '%';
        return `<tr style="${rowColor}">
          <td class="gray">${l.time || '—'}</td>
          <td><span class="badge b-tag">${l.tag || '?'}</span></td>
          <td style="font-size:13px">${(l.market || '').substring(0, 40)}</td>
          <td class="bold ${l.gap >= 0 ? 'green' : 'red'}">${(l.gap >= 0 ? '+' : '') + gapStr}</td>
          <td>${((l.prob || 0) * 100).toFixed(0)}%</td>
          <td>${l.ai_bias || '—'}</td>
          <td>${badge(l.action)}</td>
          <td style="font-size:13px" class="gray">${l.reason || '—'}</td>
        </tr>`;
      }).join('');
    } catch(e) {}
  }
  setInterval(refreshAudit, 5000);

  // ── News feed ──────────────────────────────────────────────────────────────
  let currentNewsPage = 1;
  let currentNewsFilter = 'all';

  function setFilter(f) {
    currentNewsFilter = f;
    ['all','fresh','high','low'].forEach(id => {
      const btn = document.getElementById('filter-' + id);
      if (btn) btn.classList.toggle('active-filter', id === f);
    });
    loadNews(1);
  }

  async function loadNews(page) {
    try {
      const res = await fetch('/api/news?page=' + page + '&filter=' + currentNewsFilter);
      const d = await res.json();
      currentNewsPage = d.page || 1;
      const total = d.total || 0;
      const pages = d.pages || 1;

      document.getElementById('news-total').textContent = total + ' articles';
      document.getElementById('news-page-info').textContent = 'Page ' + currentNewsPage + ' / ' + pages;
      document.getElementById('news-prev').disabled = currentNewsPage <= 1;
      document.getElementById('news-next').disabled = currentNewsPage >= pages;

      const items = d.items || [];
      if (!items.length) {
        document.getElementById('news-feed-list').innerHTML =
          '<div style="color:#484f58;text-align:center;padding:24px">No news yet</div>';
        return;
      }
      document.getElementById('news-feed-list').innerHTML = items.map(item => {
        const ts     = (item.ts || '').substring(11, 19);
        const isStale = item.pub_age_min != null && item.pub_age_min > 15;
        const age    = item.pub_age_min != null
          ? `<span style="color:#484f58;font-size:11px">${item.pub_age_min}min old</span>` : '';
        const src    = item.source ? `<span class="pill" style="font-size:11px;white-space:nowrap">${item.source}</span>` : '';
        const imp    = item.high_impact
          ? '<span class="badge b-gold" style="font-size:11px;white-space:nowrap">HIGH</span>'
          : '<span class="badge b-gray" style="font-size:11px;white-space:nowrap">LOW</span>';
        const link   = item.url
          ? `<a href="${item.url}" target="_blank" style="${isStale ? 'color:#555;' : ''}">${item.title}</a>`
          : `<span style="${isStale ? 'color:#555;' : ''}">${item.title}</span>`;
        return `<div class="news-item" style="${isStale ? 'opacity:0.45;' : ''}">
          <span class="news-time">${ts}</span>
          ${imp}${src}
          <span class="news-title">${link} ${age}</span>
        </div>`;
      }).join('');
    } catch(e) {}
  }

  function newsPage(delta) { loadNews(currentNewsPage + delta); }

  // ── Chart ──────────────────────────────────────────────────────────────────
  const STRAT_COLORS = {
    BTC:   { market: '#58a6ff', implied: '#e3b341' },
    ETH:   { market: '#3fb950', implied: '#7ee787' },
    SOL:   { market: '#bc8cff', implied: '#d2a8ff' },
    XRP:   { market: '#f0883e', implied: '#ffa657' },
    MACRO: { market: '#f85149', implied: '#ff7b72' },
  };

  let probChart = null;
  let lastHistoryFetch = 0;
  let chartMinutes = 5;

  function setChartRange(minutes) {
    chartMinutes = minutes;
    [5, 10, 30, 0].forEach(m => {
      const btn = document.getElementById('cr-' + m);
      if (btn) btn.classList.toggle('active-filter', m === minutes);
    });
    forceRefreshChart();
  }

  function forceRefreshChart() {
    lastHistoryFetch = 0;  // bypass 10s throttle
    refreshChart();
  }

  function buildChart(history, trades) {
    const labels  = history.map(h => h.t);
    const strats  = Object.keys(STRAT_COLORS);
    const datasets = [];

    strats.forEach(s => {
      const col = STRAT_COLORS[s];
      const market  = history.map(h => (h[s] ? h[s][0] : null));
      const implied = history.map(h => (h[s] ? h[s][1] : null));
      const hasData = market.some(v => v !== null);
      if (!hasData) return;

      datasets.push({
        label: s + ' Market',
        data: market,
        borderColor: col.market,
        backgroundColor: 'transparent',
        borderWidth: 2,
        pointRadius: 0,
        tension: 0.3,
        spanGaps: true,
      });
      datasets.push({
        label: s + ' Implied',
        data: implied,
        borderColor: col.implied,
        backgroundColor: 'transparent',
        borderWidth: 1.5,
        borderDash: [5, 3],
        pointRadius: 0,
        tension: 0.3,
        spanGaps: true,
      });
    });

    // Trade entry points as scatter dots on Y=trade_prob*100
    const tradePoints = trades.map(t => {
      const idx = labels.indexOf(t.time);
      if (idx < 0) {
        const closest = labels.findIndex(l => l >= t.time);
        return { x: closest >= 0 ? closest : labels.length - 1,
                 y: (t.prob || 0.5) * 100,
                 side: t.side, tag: t.tag };
      }
      return { x: idx, y: (t.prob || 0.5) * 100, side: t.side, tag: t.tag };
    }).filter(p => p.x >= 0);

    if (tradePoints.length) {
      datasets.push({
        label: 'Trades',
        data: tradePoints.map(p => ({ x: p.x, y: p.y })),
        type: 'scatter',
        pointRadius: 7,
        pointHoverRadius: 9,
        backgroundColor: tradePoints.map(p => p.side === 'YES' ? '#3fb950' : '#f85149'),
        borderColor: '#0d1117',
        borderWidth: 2,
        showLine: false,
      });
    }

    const ctx = document.getElementById('prob-chart').getContext('2d');
    if (probChart) { probChart.destroy(); probChart = null; }

    probChart = new Chart(ctx, {
      type: 'line',
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: {
            ticks: {
              color: '#8b949e',
              maxTicksLimit: 10,
              font: { size: 12 },
            },
            grid: { color: '#21262d' },
          },
          y: {
            min: 0, max: 100,
            ticks: {
              color: '#8b949e',
              font: { size: 12 },
              callback: v => v + '%',
            },
            grid: { color: '#21262d' },
          },
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: '#161b22',
            borderColor: '#30363d',
            borderWidth: 1,
            titleColor: '#e6edf3',
            bodyColor: '#8b949e',
            callbacks: {
              label: ctx => ctx.dataset.label + ': ' + (ctx.parsed.y || 0).toFixed(1) + '%',
            },
          },
        },
      },
    });

    // Custom legend
    const legendEl = document.getElementById('chart-legend');
    const shown = new Set();
    legendEl.innerHTML = datasets
      .filter(d => { if (shown.has(d.label)) return false; shown.add(d.label); return true; })
      .map(d => {
        const dash = d.borderDash ? 'border-top: 2px dashed ' : 'border-top: 2px solid ';
        return `<span style="display:flex;align-items:center;gap:6px">
          <span style="${dash}${d.borderColor || '#8b949e'};width:22px;display:inline-block"></span>
          <span style="color:#8b949e">${d.label}</span>
        </span>`;
      }).join('');
  }

  async function refreshChart() {
    const now = Date.now();
    if (now - lastHistoryFetch < 10000) return;
    lastHistoryFetch = now;
    try {
      const url = chartMinutes > 0
        ? '/api/history?minutes=' + chartMinutes
        : '/api/history';
      const [hRes, tRes] = await Promise.all([fetch(url), fetch('/api/trades')]);
      const history = await hRes.json();
      const trades  = await tRes.json();
      if (history.length > 0) buildChart(history, trades);
    } catch(e) {}
  }

  setInterval(refresh, 1000);
  setInterval(refreshChart, 10000);
  setInterval(() => { if (currentNewsPage === 1) loadNews(1); }, 30000);
  setInterval(refreshErrors, 15000);
  refresh();
  refreshChart();
  loadNews(1);
  refreshErrors();

  let _errorsCleared = false;
  function clearErrorView() { document.getElementById('error-body').innerHTML = '<span style="color:#8b949e">Cleared (errors still logged to file).</span>'; _errorsCleared = true; }

  async function refreshErrors() {
    if (_errorsCleared) return;
    try {
      const r = await fetch('/api/errors');
      const errors = await r.json();
      const el = document.getElementById('error-body');
      const cnt = document.getElementById('error-count');
      if (!errors.length) {
        el.innerHTML = '<span style="color:#8b949e">No errors logged.</span>';
        cnt.textContent = '';
        document.getElementById('error-card').style.borderLeftColor = '#30363d';
        return;
      }
      document.getElementById('error-card').style.borderLeftColor = '#f85149';
      cnt.textContent = `(${errors.length})`;
      el.innerHTML = [...errors].reverse().slice(0,20).map(e =>
        `<div style="padding:3px 0;border-bottom:1px solid #21262d">
          <span style="color:#8b949e">${e.time}</span>
          <span style="color:#f0883e;margin:0 6px">[${e.tag}]</span>
          <span style="color:#f85149">${e.error}</span>
          ${e.context ? `<span style="color:#8b949e"> — ${e.context}</span>` : ''}
        </div>`
      ).join('');
    } catch(e) {}
  }

  // ── Strategy toggles ────────────────────────────────────────────────────────
  const STRAT_LABELS = {
    'BTC5M-STRAT': 'BTC 5M', 'BTC-STRAT': 'BTC Daily',
    'ETH-STRAT': 'ETH Daily', 'SOL-STRAT': 'SOL Daily',
    'XRP-STRAT': 'XRP Daily', 'MACRO-STRAT': 'MACRO',
  };

  async function loadStrategyToggles() {
    const container = document.getElementById('strat-toggles');
    if (!container) return;
    try {
      const r = await fetch('/api/strategy/config');
      const cfg = await r.json();
      container.innerHTML = Object.keys(STRAT_LABELS).map(function(key) {
        const on  = cfg[key] !== false;
        const bg  = on ? '#238636' : '#21262d';
        const col = on ? '#fff'    : '#8b949e';
        const brd = on ? '#2ea043' : '#30363d';
        return '<button onclick="toggleStrategy(\'' + key + '\')" id="strat-btn-' + key + '" ' +
          'style="padding:6px 14px;border-radius:20px;border:1px solid ' + brd + ';cursor:pointer;' +
          'font-size:13px;font-weight:600;background:' + bg + ';color:' + col + '">' +
          (on ? 'ON' : 'OFF') + ' ' + STRAT_LABELS[key] + '</button>';
      }).join('');
    } catch(e) {
      container.innerHTML = '<span style="color:#f85149;font-size:12px">Error: ' + e + '</span>';
    }
  }

  async function toggleStrategy(name) {
    try {
      const r = await fetch('/api/strategy/toggle', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({strategy: name}),
      });
      const d  = await r.json();
      const on = d.enabled;
      const btn = document.getElementById('strat-btn-' + name);
      if (btn) {
        btn.style.background  = on ? '#238636' : '#21262d';
        btn.style.color       = on ? '#fff' : '#8b949e';
        btn.style.borderColor = on ? '#2ea043' : '#30363d';
        btn.textContent       = (on ? 'ON' : 'OFF') + ' ' + STRAT_LABELS[name];
      }
    } catch(e) {}
  }

  window.addEventListener('load', loadStrategyToggles);
  setInterval(loadStrategyToggles, 30000);
</script>
</body>
</html>"""


INTELLIGENCE_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Intelligence Hub - Polymarket Bot</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: #0d1117; color: #e6edf3; font-family: 'Segoe UI', system-ui, sans-serif; padding: 20px; }
    .header { display: flex; align-items: center; gap: 14px; padding: 16px 22px; background: #161b22; border: 1px solid #30363d; border-radius: 10px; margin-bottom: 24px; }
    .header-title { font-size: 22px; font-weight: 700; }
    .header-nav { margin-left: 20px; display: flex; gap: 15px; }
    .nav-link { color: #58a6ff; text-decoration: none; font-size: 14px; font-weight: 600; }
    .nav-link:hover { text-decoration: underline; }
    .card { background: #161b22; border: 1px solid #30363d; border-radius: 10px; padding: 30px; }
    .card-title { font-size: 11px; font-weight: 700; color: #e6edf3; text-transform: uppercase; letter-spacing: 1.2px; margin-bottom: 20px; }
    .report-card { border-left: 4px solid #a371f7; background: #1c152d55 !important; }
    .report-directive { background: #38235c; padding: 12px; border-radius: 8px; margin: 10px 0; border: 1px solid #a371f755; color: #d4bbff; font-size: 14px; }
    .btn-audit { background: #a371f7; border: none; color: white; padding: 12px 24px; border-radius: 8px; cursor: pointer; font-weight: bold; font-size: 14px; transition: 0.2s; }
    .btn-audit:hover { background: #b38df9; transform: translateY(-1px); }
    .btn-audit:disabled { background: #30363d; cursor: not-allowed; }
    .period-btn { background: #21262d; border: 1px solid #30363d; color: #8b949e; padding: 6px 14px; border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 600; transition: 0.15s; }
    .period-btn:hover { border-color: #a371f7; color: #e6edf3; }
    .period-btn.active { background: #2d1f4a; border-color: #a371f7; color: #d4bbff; }
    .gray { color: #8b949e; }
    .blue { color: #58a6ff; }
    .green { color: #3fb950; }
  </style>
</head>
<body>
  <div class="header">
    <div class="header-title">Polymarket Bot</div>
    <div class="header-nav">
      <a href="/" class="nav-link">Dashboard</a>
      <a href="/news" class="nav-link">News Hub 🗞️</a>
      <a href="/intelligence" class="nav-link" style="color: #e6edf3; border-bottom: 2px solid #58a6ff;">Intelligence Hub 🧠</a>
      <a href="/btc5min" class="nav-link">BTC 5-Min ⚡</a>
      <a href="/markets" class="nav-link">Markets 🎯</a>
      <a href="/trades" class="nav-link">Trades 📊</a>
      <a href="/history" class="nav-link">History 📅</a>
      <a href="/errors" class="nav-link">Error Log 🔴</a>
      <a href="/logs" class="nav-link">Decision Log 📋</a>
    </div>
  </div>

  <div class="card report-card">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px; flex-wrap:wrap; gap:12px;">
      <div class="card-title" style="margin-bottom:0">🧠 AI Strategic Post-Mortem (Intelligence Loop)</div>
      <button class="btn-audit" onclick="runAudit()" id="audit-btn">Run Forensic Audit</button>
    </div>
    <div style="display:flex; gap:8px; margin-bottom:20px; align-items:center;">
      <span style="font-size:11px;color:#8b949e;text-transform:uppercase;letter-spacing:.5px">Período:</span>
      <button class="period-btn active" id="p-today"  onclick="setPeriod('today')">Hoy</button>
      <button class="period-btn"        id="p-7d"     onclick="setPeriod('7d')">7 días</button>
      <button class="period-btn"        id="p-30d"    onclick="setPeriod('30d')">30 días</button>
      <button class="period-btn"        id="p-all"    onclick="setPeriod('all')">Todo</button>
      <span id="period-info" style="font-size:11px;color:#8b949e;margin-left:8px"></span>
    </div>
    <div id="report-content">
      <p class="gray">Loading previous report...</p>
    </div>
  </div>

  <script>
    function renderReport(d) {
      const content = document.getElementById('report-content');
      if (!d || Object.keys(d).length === 0) {
        content.innerHTML = `<p class="gray">No report yet. Click "Run Forensic Audit" to generate one.</p>`;
        return;
      }
      if (d.error) {
        content.innerHTML = `<p style="color:#f85149">⚠ ${d.error}</p>`;
        return;
      }
      const statusColor = d.overall_status === 'OK' ? '#3fb950' : d.overall_status === 'WARNING' ? '#d29922' : '#f85149';
      content.innerHTML = `
        <div style="margin-bottom:20px">
          <span style="background:${statusColor}; color:white; padding:6px 12px; border-radius:6px; font-weight:bold; font-size:13px">${d.overall_status}</span>
          <span class="gray" style="margin-left:15px; font-size:14px">Generated: ${new Date(d.generated_at).toLocaleString()}</span>
        </div>
        <p style="margin-bottom:25px; font-size:16px; line-height:1.7; color:#c9d1d9; border-left: 3px solid #30363d; padding-left: 20px;">${d.summary_analysis}</p>
        <div style="display:grid; grid-template-columns: 1fr 1fr; gap:30px;">
          <div>
            <strong style="color:#58a6ff; font-size:13px; text-transform:uppercase; letter-spacing:1px">Key Findings</strong>
            <ul style="margin-left:20px; margin-top:12px; font-size:14px; color:#8b949e">
              ${d.key_findings.map(f => `<li style="margin-bottom:8px">${f}</li>`).join('')}
            </ul>
          </div>
          <div>
            <strong style="color:#3fb950; font-size:13px; text-transform:uppercase; letter-spacing:1px">Strategic Directives</strong>
            <div style="margin-top:12px">
              ${d.strategic_directives.map(dir => `<div class="report-directive">${dir}</div>`).join('')}
            </div>
          </div>
        </div>
      `;
    }

    let currentPeriod = 'today';

    function setPeriod(p) {
      currentPeriod = p;
      document.querySelectorAll('.period-btn').forEach(b => b.classList.remove('active'));
      document.getElementById('p-' + p).classList.add('active');
      const labels = {today:'Hoy', '7d':'Últimos 7 días', '30d':'Últimos 30 días', all:'Todo el historial'};
      document.getElementById('period-info').textContent = labels[p] || '';
      // Load saved report for this period
      document.getElementById('report-content').innerHTML = '<p class="gray">Cargando reporte guardado...</p>';
      fetch(`/api/post-mortem-report?period=${p}`).then(r=>r.json()).then(d=>renderReport(d));
    }

    async function runAudit() {
      const btn = document.getElementById('audit-btn');
      const content = document.getElementById('report-content');
      btn.disabled = true;
      btn.innerText = "Analizando con Gemini...";

      try {
        const res = await fetch(`/api/post-mortem-trigger?period=${currentPeriod}`);
        const d = await res.json();
        renderReport(d);
      } catch (e) {
        content.innerHTML = `<p style="color:#f85149">Connection error with forensic engine</p>`;
      } finally {
        btn.disabled = false;
        btn.innerText = "Run Forensic Audit";
      }
    }

    // Load initial report for default period (today)
    fetch('/api/post-mortem-report?period=today').then(r => r.json()).then(d => renderReport(d));
  </script>
</body>
</html>"""


BTC5MIN_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>BTC 5-Min - Polymarket Bot</title>
  <style>
    * { box-sizing:border-box; margin:0; padding:0; }
    body { background:#0d1117; color:#e6edf3; font-family:'Segoe UI',system-ui,sans-serif; padding:20px; font-size:15px; line-height:1.4; }
    .header { display:flex; align-items:center; gap:14px; padding:16px 22px; background:#161b22; border:1px solid #30363d; border-radius:10px; margin-bottom:16px; }
    .dot { width:13px; height:13px; border-radius:50%; background:#3fb950; flex-shrink:0; box-shadow:0 0 8px #3fb950aa; animation:pulse 2s infinite; }
    .dot.offline { background:#f85149; box-shadow:0 0 8px #f85149aa; animation:none; }
    @keyframes pulse { 0%,100%{opacity:1;box-shadow:0 0 8px #3fb950aa} 50%{opacity:.5;box-shadow:none} }
    .header-title { font-size:22px; font-weight:700; }
    .header-nav { margin-left:20px; display:flex; gap:15px; }
    .nav-link { color:#58a6ff; text-decoration:none; font-size:14px; font-weight:600; }
    .nav-link:hover { text-decoration:underline; }
    .header-update { margin-left:auto; font-size:13px; color:#8b949e; }
    .card { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:20px; margin-bottom:16px; }
    .card-title { font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:1.2px; margin-bottom:14px; color:#c9d1d9; }
    .top-grid { display:grid; grid-template-columns:1fr 1fr 1fr; gap:16px; margin-bottom:16px; }
    @media(max-width:900px) { .top-grid { grid-template-columns:1fr 1fr; } }
    .big-val { font-size:32px; font-weight:700; margin-bottom:4px; }
    .sub-lbl { font-size:13px; color:#8b949e; margin-top:4px; }
    .sig-grid { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }
    @media(max-width:900px) { .sig-grid { grid-template-columns:repeat(2,1fr); } }
    .sig-cell { background:#0d1117; border-radius:8px; padding:14px 12px; text-align:center; }
    .sig-cell .lbl { font-size:11px; color:#c9d1d9; text-transform:uppercase; letter-spacing:.5px; margin-bottom:8px; }
    .sig-cell .val { font-size:22px; font-weight:700; }
    .timer-bar { background:#21262d; border-radius:6px; height:10px; overflow:hidden; margin-top:10px; }
    .timer-fill { height:100%; border-radius:6px; transition:width .5s, background .5s; }
    table { width:100%; border-collapse:collapse; font-size:14px; }
    th { text-align:left; padding:10px 12px; color:#c9d1d9; border-bottom:1px solid #21262d; font-weight:600; font-size:12px; text-transform:uppercase; letter-spacing:.5px; }
    td { padding:9px 12px; border-bottom:1px solid #1c2128; vertical-align:middle; }
    tr:hover td { background:#1c2128; }
    .no-data { text-align:center; padding:32px; color:#8b949e; }
    .badge { display:inline-block; padding:3px 10px; border-radius:4px; font-size:12px; font-weight:700; }
    .b-green { background:#0d2c0d; color:#3fb950; border:1px solid #1f4d1f; }
    .b-red   { background:#2c0d0d; color:#f85149; border:1px solid #4a1c1c; }
    .b-gray  { background:#1c2128; color:#8b949e; border:1px solid #30363d; }
    .green { color:#3fb950; } .red { color:#f85149; } .gray { color:#8b949e; } .gold { color:#e3b341; }
    .state-badge { display:inline-block; padding:6px 16px; border-radius:6px; font-size:14px; font-weight:700; letter-spacing:.5px; }
    .s-YES          { background:#0d2c0d; color:#3fb950; border:1px solid #1f4d1f; }
    .s-NO           { background:#2c0d0d; color:#f85149; border:1px solid #4a1c1c; }
    .s-KILL_SWITCH  { background:#2c200a; color:#e3b341; border:1px solid #4a3a10; }
    .s-NO_MARKET    { background:#1c2128; color:#8b949e; border:1px solid #30363d; }
    .s-OUT_OF_WINDOW{ background:#0d1f2c; color:#79c0ff; border:1px solid #1a3a50; }
    .s-DISABLED     { background:#161b22; color:#8b949e; border:1px solid #30363d; }
    .s-COOLDOWN     { background:#21262d; color:#8b949e; border:1px solid #30363d; }
    .s-HOLD         { background:#21262d; color:#8b949e; border:1px solid #30363d; }
    .s-FLAT_REGIME  { background:#1c150a; color:#d29922; border:1px solid #4a3000; }
    .s-MARKET_CLOSED{ background:#1c0d0d; color:#8b949e; border:1px solid #3a1c1c; }
    @keyframes flash-up   { 0%,100%{background:transparent} 35%{background:rgba(63,185,80,0.22)} }
    @keyframes flash-down { 0%,100%{background:transparent} 35%{background:rgba(248,81,73,0.22)} }
    @keyframes prob-pulse { 0%,100%{opacity:1} 50%{opacity:0.35} }
    @keyframes arb-blink  { 0%,100%{opacity:1;box-shadow:0 0 6px currentColor} 50%{opacity:0.25;box-shadow:none} }
    .flash-up   { animation:flash-up   0.5s ease; border-radius:6px; }
    .flash-down { animation:flash-down 0.5s ease; border-radius:6px; }
    .prob-pulse { animation:prob-pulse 0.4s ease; }
    .arb-blink  { animation:arb-blink  0.75s ease-in-out infinite; }
  </style>
</head>
<body>
  <div class="header">
    <div class="dot" id="dot"></div>
    <div class="header-title">Polymarket Bot</div>
    <div class="header-nav">
      <a href="/" class="nav-link">Dashboard</a>
      <a href="/news" class="nav-link">News Hub 🗞️</a>
      <a href="/intelligence" class="nav-link">Intelligence Hub 🧠</a>
      <a href="/btc5min" class="nav-link" style="color:#e6edf3; border-bottom:2px solid #58a6ff;">BTC 5-Min ⚡</a>
      <a href="/markets" class="nav-link">Markets 🎯</a>
      <a href="/trades" class="nav-link">Trades 📊</a>
      <a href="/history" class="nav-link">History 📅</a>
      <a href="/errors" class="nav-link">Error Log 🔴</a>
      <a href="/logs" class="nav-link">Decision Log 📋</a>
    </div>
    <div class="header-update" id="last-update">—</div>
  </div>

  <div class="top-grid">
    <div class="card">
      <div class="card-title">BTC Price</div>
      <div style="display:flex;align-items:baseline;gap:8px;margin-bottom:2px;">
        <span style="font-size:10px;color:#8b949e;font-weight:600;letter-spacing:.06em;flex-shrink:0">ORACLE</span>
        <div class="big-val green" id="btc-price" style="margin:0">—</div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;min-height:22px;">
        <span style="font-size:10px;color:#8b949e;font-weight:600;letter-spacing:.06em;flex-shrink:0">CHAINLINK</span>
        <span style="font-size:17px;font-weight:700;color:#a371f7;" id="cl-live-price">—</span>
        <span id="oracle-badge" style="display:none;font-size:11px;font-weight:700;padding:2px 7px;border-radius:4px;letter-spacing:.03em">—</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;min-height:22px;">
        <span style="font-size:10px;color:#8b949e;font-weight:600;letter-spacing:.06em;flex-shrink:0">BINANCE</span>
        <span style="font-size:17px;font-weight:700;color:#f0883e;" id="binance-price">—</span>
        <span id="binance-spread-badge" style="display:none;font-size:11px;font-weight:700;padding:2px 7px;border-radius:4px;letter-spacing:.03em">—</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;min-height:22px;">
        <span style="font-size:10px;color:#8b949e;font-weight:600;letter-spacing:.06em;flex-shrink:0">CL STRIKE</span>
        <span style="font-size:17px;font-weight:700;color:#79c0ff;" id="poly-refer">—</span>
        <span id="spread-badge" style="display:none;font-size:11px;font-weight:700;padding:2px 7px;border-radius:4px;letter-spacing:.03em">—</span>
      </div>
      <div class="sub-lbl">Momentum 30s: <span id="mom-30s" style="font-weight:700">—</span></div>
    </div>
    <div class="card">
      <div class="card-title">Active Market</div>
      <div style="font-size:13px; font-weight:600; margin-bottom:10px; color:#e6edf3; min-height:36px;" id="market-name">Searching...</div>
      <div class="sub-lbl">Time remaining: <span id="secs-left" style="font-weight:700; font-size:16px; color:#e6edf3;">—</span>s</div>
      <div class="timer-bar"><div class="timer-fill" id="timer-fill" style="width:0%;background:#3fb950;"></div></div>
    </div>
    <div class="card">
      <div class="card-title">Current Signal</div>
      <div style="margin-bottom:10px"><span class="state-badge s-NO_MARKET" id="state-badge">NO_MARKET</span></div>
      <div class="sub-lbl">Gap: <span id="gap-sm" style="font-weight:700; font-size:16px;">—</span></div>
      <div class="sub-lbl" style="margin-top:4px">Daily loss: <span id="daily-loss" style="font-weight:600">—</span></div>
    </div>
  </div>

  <div class="card">
    <div class="card-title">Signal Components</div>
    <div class="sig-grid">
      <div class="sig-cell"><div class="lbl">Poly Prob</div><div class="val" id="poly-prob">—</div></div>
      <div class="sig-cell"><div class="lbl">Implied Prob</div><div class="val" id="implied-prob">—</div></div>
      <div class="sig-cell"><div class="lbl">Gap</div><div class="val" id="gap-big">—</div></div>
      <div class="sig-cell"><div class="lbl">Candle Signal</div><div class="val" id="candle-sig">—</div></div>
      <div class="sig-cell"><div class="lbl">OB Imbalance</div><div class="val" id="ob-imb">—</div></div>
      <div class="sig-cell"><div class="lbl">Poly OB</div><div class="val" id="poly-ob-imb">—</div></div>
      <div class="sig-cell"><div class="lbl">Trades Today</div><div class="val" id="trades-today">—</div></div>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px;">
    <div class="card-title">P&amp;L Summary — Today</div>
    <div class="sig-grid" style="grid-template-columns:repeat(6,1fr);">
      <div class="sig-cell"><div class="lbl">Total PnL</div><div class="val" id="total-pnl">—</div></div>
      <div class="sig-cell" id="wr-cell"><div class="lbl">Win Rate</div><div class="val" id="win-rate">—</div></div>
      <div class="sig-cell"><div class="lbl">Wins</div><div class="val green" id="wins">—</div></div>
      <div class="sig-cell"><div class="lbl">Losses</div><div class="val red" id="losses">—</div></div>
      <div class="sig-cell"><div class="lbl">Resolved</div><div class="val" id="resolved">—</div></div>
      <div class="sig-cell" id="rr-cell" title="Ganancia media / Pérdida media. &lt;1.0 = insostenible">
        <div class="lbl">Avg R/R</div>
        <div class="val" id="risk-reward">—</div>
        <div style="font-size:10px;color:#8b949e;margin-top:2px" id="rr-detail"></div>
      </div>
    </div>
    <div id="asymmetry-alert" style="display:none;margin-top:10px;padding:9px 16px;background:#1f1200;border:1px solid #d29922;border-radius:6px;color:#e3b341;font-size:13px;font-weight:700;letter-spacing:.3px;">
      ⚠ CRITICAL ASYMMETRY — Win Rate &lt; 50% + R/R &lt; 1.2x. Losses average more than wins. Review signals.
    </div>
    <div id="asymmetry-ok" style="display:none;margin-top:10px;padding:9px 16px;background:#0d2c0d;border:1px solid #1f4d1f;border-radius:6px;color:#3fb950;font-size:13px;font-weight:700;letter-spacing:.3px;">
      ✓ System statistically healthy — R/R ≥ 1.2x
    </div>
    <div style="margin-top:14px;border-top:1px solid #21262d;padding-top:12px">
      <div style="font-size:11px;color:#8b949e;text-transform:uppercase;letter-spacing:.5px;margin-bottom:10px">Signal Breakdown</div>
      <div style="display:grid;grid-template-columns:repeat(6,1fr);gap:8px" id="signal-breakdown">
        <div style="text-align:center"><div style="font-size:10px;color:#8b949e">YES WR</div><div id="wr-yes" style="font-size:16px;font-weight:700">—</div></div>
        <div style="text-align:center"><div style="font-size:10px;color:#8b949e">NO WR</div><div id="wr-no" style="font-size:16px;font-weight:700">—</div></div>
        <div style="text-align:center;border-left:1px solid #21262d;padding-left:8px"><div style="font-size:10px;color:#8b949e">Gap 10-15%</div><div id="wr-gap-sm" style="font-size:16px;font-weight:700">—</div></div>
        <div style="text-align:center"><div style="font-size:10px;color:#8b949e">Gap 15-25%</div><div id="wr-gap-md" style="font-size:16px;font-weight:700">—</div></div>
        <div style="text-align:center"><div style="font-size:10px;color:#8b949e">Gap 25%+</div><div id="wr-gap-lg" style="font-size:16px;font-weight:700">—</div></div>
        <div style="text-align:center;border-left:1px solid #21262d;padding-left:8px"><div style="font-size:10px;color:#8b949e">Streak</div><div id="loss-streak" style="font-size:16px;font-weight:700">—</div></div>
      </div>
    </div>
  </div>

  <div class="card" id="last-decision-card" style="display:none; border-left:4px solid #58a6ff; margin-bottom:16px;">
    <div class="card-title" style="margin-bottom:10px">Last Signal Decision</div>
    <div style="display:grid; grid-template-columns:auto 1fr; gap:6px 20px; font-size:14px;" id="last-decision-body"></div>
  </div>

  <div class="card" style="margin-bottom:16px; border-left:3px solid #388bfd;">
    <div class="card-title">Oracle Sync</div>
    <div style="display:grid; grid-template-columns:auto 1fr; gap:6px 20px; font-size:14px;" id="oracle-body">
      <span class="gray">Last check</span><span id="oracle-last">—</span>
      <span class="gray">Open positions</span><span id="oracle-open">—</span>
      <span class="gray">Resolved this scan</span><span id="oracle-resolved">—</span>
      <span class="gray">Next check in</span><span id="oracle-next">—</span>
    </div>
  </div>

  <div class="card" id="open-pos-card" style="display:none; border-left:4px solid #e3b341; margin-bottom:16px;">
    <div class="card-title" style="margin-bottom:10px">Open Position — Waiting Resolution</div>
    <div style="display:grid; grid-template-columns:auto 1fr; gap:6px 20px; font-size:14px;" id="open-pos-body"></div>
  </div>

  <div class="card">
    <div class="card-title">Recent Trades — BTC 5-Min</div>
    <table>
      <thead><tr><th>Time</th><th>Market</th><th>Side</th><th>Bet</th><th>Entry vs Target</th><th>Target</th><th>BTC Exit</th><th>BTC Δ</th><th>P&amp;L</th><th>Result</th></tr></thead>
      <tbody id="trades-tbody">
        <tr><td colspan="10" class="no-data">No trades yet — waiting for signals...</td></tr>
      </tbody>
    </table>
  </div>

  <div class="card" style="margin-top:16px; border-left:3px solid #58a6ff;">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">
      <div class="card-title" style="margin:0">Polymarket Activity — Wallet Real</div>
      <button id="sync-pnl-btn" onclick="syncPnL()" style="background:#238636;color:#fff;border:none;padding:6px 14px;border-radius:6px;cursor:pointer;font-size:13px;font-weight:600">⟳ Sync PnL</button>
    </div>
    <div id="sync-status" style="font-size:12px;color:#8b949e;margin-bottom:8px;"></div>
    <table>
      <thead><tr><th>Time</th><th>Type</th><th>Side</th><th>Outcome</th><th>Shares</th><th>Price</th><th>USDC</th></tr></thead>
      <tbody id="poly-activity-tbody">
        <tr><td colspan="7" class="no-data">Loading...</td></tr>
      </tbody>
    </table>
  </div>

  <script>
    function fmtPct(n) { return n == null ? '—' : (n * 100).toFixed(1) + '%'; }
    function fmtPctSigned(n) { return n == null ? '—' : (n > 0 ? '+' : '') + (n * 100).toFixed(1) + '%'; }

    // ── Flash state ───────────────────────────────────────────────────────────
    let _prevBtc = null, _prevPoly = null, _prevGap = null;
    function _flash(elId, cls) {
      const el = document.getElementById(elId);
      if (!el) return;
      el.classList.remove('flash-up','flash-down','prob-pulse');
      void el.offsetWidth;   // force reflow so animation restarts
      el.classList.add(cls);
      setTimeout(() => el && el.classList.remove(cls), 550);
    }

    // ── Strategy toggles ──────────────────────────────────────────────────────
    const STRAT_LABELS = {
      'BTC5M-STRAT': 'BTC 5M',
      'BTC-STRAT':   'BTC Daily',
      'ETH-STRAT':   'ETH Daily',
      'SOL-STRAT':   'SOL Daily',
      'XRP-STRAT':   'XRP Daily',
      'MACRO-STRAT': 'MACRO',
    };

    async function loadStrategyToggles() {
      const container = document.getElementById('strat-toggles');
      if (!container) return;
      try {
        const r   = await fetch('/api/strategy/config');
        const cfg = await r.json();
        const btns = Object.keys(STRAT_LABELS).map(function(key) {
          const label = STRAT_LABELS[key];
          const on = cfg[key] !== false;
          const bg  = on ? '#238636' : '#21262d';
          const col = on ? '#fff'    : '#8b949e';
          const brd = on ? '#2ea043' : '#30363d';
          const sym = on ? 'ON'      : 'OFF';
          return '<button onclick="toggleStrategy(\'' + key + '\')" id="strat-btn-' + key + '" ' +
            'style="padding:6px 14px;border-radius:20px;border:1px solid ' + brd + ';cursor:pointer;' +
            'font-size:13px;font-weight:600;background:' + bg + ';color:' + col + '">' +
            sym + ' ' + label + '</button>';
        });
        container.innerHTML = btns.join('');
      } catch(e) {
        container.innerHTML = '<span style="color:#f85149;font-size:12px">Error: ' + e.message + '</span>';
      }
    }

    async function toggleStrategy(name) {
      try {
        const r   = await fetch('/api/strategy/toggle', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({strategy: name}),
        });
        const d   = await r.json();
        const btn = document.getElementById('strat-btn-' + name);
        const on  = d.enabled;
        btn.style.background   = on ? '#238636' : '#21262d';
        btn.style.color        = on ? '#fff' : '#8b949e';
        btn.style.borderColor  = on ? '#2ea043' : '#30363d';
        btn.textContent        = (on ? 'ON ' : 'OFF ') + STRAT_LABELS[name];
      } catch(e) {}
    }

    window.addEventListener('load', loadStrategyToggles);
    setInterval(loadStrategyToggles, 30000);

    async function refresh() {
      try {
        const r = await fetch('/api/status5min');
        const d = await r.json();
        if (d.error) { document.getElementById('dot').className = 'dot offline'; return; }
        document.getElementById('dot').className = 'dot';
        document.getElementById('last-update').textContent = 'Updated ' + new Date().toLocaleTimeString();

        const price = d.btc_price || 0;
        if (_prevBtc !== null && price !== _prevBtc && price > 0)
          _flash('btc-price', price > _prevBtc ? 'flash-up' : 'flash-down');
        _prevBtc = price;
        document.getElementById('btc-price').textContent = '$' + price.toLocaleString(undefined, {maximumFractionDigits: 0});

        // ── Chainlink live price + oracle status ──────────────────────────────
        const clLiveEl    = document.getElementById('cl-live-price');
        const oracleBadge = document.getElementById('oracle-badge');
        const clPrice     = d.chainlink_live || 0;
        if (clPrice > 0) {
          clLiveEl.textContent = '$' + clPrice.toLocaleString(undefined, {maximumFractionDigits: 0});
          const oracleUpdated = d.oracle_updated || false;
          oracleBadge.style.display    = 'inline-block';
          oracleBadge.textContent      = oracleUpdated ? 'UPDATED' : 'STATIC';
          oracleBadge.style.background = oracleUpdated ? 'rgba(63,185,80,0.15)' : 'rgba(139,148,158,0.15)';
          oracleBadge.style.color      = oracleUpdated ? '#3fb950' : '#8b949e';
          oracleBadge.style.border     = '1px solid ' + (oracleUpdated ? '#2ea043' : '#30363d');
        } else {
          clLiveEl.textContent      = '—';
          oracleBadge.style.display = 'none';
        }

        // ── Binance WebSocket live price + CL spread ─────────────────────────
        const bnPriceEl    = document.getElementById('binance-price');
        const bnSpreadBadge = document.getElementById('binance-spread-badge');
        const bnPrice      = d.binance_price || 0;
        if (bnPrice > 0) {
          bnPriceEl.textContent = '$' + bnPrice.toLocaleString(undefined, {maximumFractionDigits: 0});
          const bnSpreadPct = clPrice > 0 ? ((bnPrice - clPrice) / clPrice * 100) : 0;
          if (Math.abs(bnSpreadPct) >= 0.05) {
            bnSpreadBadge.style.display    = 'inline-block';
            bnSpreadBadge.textContent      = (bnSpreadPct >= 0 ? '+' : '') + bnSpreadPct.toFixed(2) + '%';
            const isUp = bnSpreadPct > 0;
            bnSpreadBadge.style.background = isUp ? 'rgba(63,185,80,0.15)' : 'rgba(248,81,73,0.15)';
            bnSpreadBadge.style.color      = isUp ? '#3fb950' : '#f85149';
            bnSpreadBadge.style.border     = '1px solid ' + (isUp ? '#2ea043' : '#da3633');
          } else {
            bnSpreadBadge.style.display = 'none';
          }
        } else {
          bnPriceEl.textContent      = '—';
          bnSpreadBadge.style.display = 'none';
        }

        // ── Arb comparison: Binance spot vs Chainlink strike ──────────────────
        const ptb         = d.price_to_beat || 0;
        const polyReferEl = document.getElementById('poly-refer');
        const spreadBadge = document.getElementById('spread-badge');
        if (ptb > 0 && price > 0) {
          polyReferEl.textContent = '$' + ptb.toLocaleString(undefined, {maximumFractionDigits: 0});
          const spreadUsd  = price - ptb;                         // + = BTC above strike
          const aboveTarget = spreadUsd >= 0;
          const sign        = aboveTarget ? '+$' : '-$';
          spreadBadge.textContent = sign + Math.abs(spreadUsd).toFixed(0);
          spreadBadge.style.display     = 'inline-block';
          spreadBadge.style.background  = aboveTarget ? 'rgba(63,185,80,0.15)'  : 'rgba(248,81,73,0.15)';
          spreadBadge.style.color       = aboveTarget ? '#3fb950' : '#f85149';
          spreadBadge.style.border      = '1px solid ' + (aboveTarget ? '#2ea043' : '#f85149');
          // Blink when strategy gap exceeds entry threshold (10%)
          const gapAbs = Math.abs(d.gap || 0);
          if (gapAbs >= 0.10) spreadBadge.classList.add('arb-blink');
          else                 spreadBadge.classList.remove('arb-blink');
        } else {
          polyReferEl.textContent = '—';
          spreadBadge.style.display = 'none';
          spreadBadge.classList.remove('arb-blink');
        }

        const mom = d.momentum_30s || 0;
        const momEl = document.getElementById('mom-30s');
        momEl.textContent = fmtPctSigned(mom);
        momEl.style.color = mom > 0.001 ? '#3fb950' : mom < -0.001 ? '#f85149' : '#8b949e';

        document.getElementById('market-name').textContent = d.current_market || 'Searching for 5-min market...';
        // Live countdown from end timestamp — not stale seconds_remaining
        const endTs = d.market_end_ts;
        const secs = endTs ? Math.max(0, Math.round(endTs - Date.now() / 1000)) : (d.seconds_remaining || 0);
        document.getElementById('secs-left').textContent = secs;
        const timerPct = Math.min(100, Math.max(0, (300 - secs) / 300 * 100));
        const timerColor = secs < 60 ? '#f85149' : secs < 120 ? '#e3b341' : '#3fb950';
        document.getElementById('timer-fill').style.width = timerPct + '%';
        document.getElementById('timer-fill').style.background = timerColor;

        // Check if BTC5M is disabled via strategy config
        let state = d.state || 'NO_MARKET';
        try {
          const cfgR = await fetch('/api/strategy/config');
          const cfg  = await cfgR.json();
          if (cfg['BTC5M-STRAT'] === false) state = 'DISABLED';
        } catch(e) {}
        const badge = document.getElementById('state-badge');
        badge.textContent = state;
        badge.className = 'state-badge s-' + (state === 'DISABLED' ? 'DISABLED' : state);

        const gap = d.gap || 0;
        const gapSmEl = document.getElementById('gap-sm');
        gapSmEl.textContent = fmtPctSigned(gap);
        gapSmEl.style.color = gap > 0 ? '#3fb950' : gap < 0 ? '#f85149' : '#8b949e';

        const dl = d.daily_loss_pct || 0;
        const dlEl = document.getElementById('daily-loss');
        dlEl.textContent = fmtPct(dl);
        dlEl.style.color = dl > 0.015 ? '#f85149' : dl > 0.01 ? '#e3b341' : '#8b949e';

        const newPoly = d.poly_prob || 0;
        if (_prevPoly !== null && newPoly !== _prevPoly) _flash('poly-prob', 'prob-pulse');
        _prevPoly = newPoly;
        document.getElementById('poly-prob').textContent = fmtPct(d.poly_prob);
        document.getElementById('implied-prob').textContent = fmtPct(d.implied_prob);
        const gapBigEl = document.getElementById('gap-big');
        const newGap = d.gap || 0;
        if (_prevGap !== null && newGap !== _prevGap)
          _flash('gap-big', Math.abs(newGap) > Math.abs(_prevGap) ? 'flash-up' : 'prob-pulse');
        _prevGap = newGap;
        gapBigEl.textContent = fmtPctSigned(gap);
        gapBigEl.style.color = Math.abs(gap) >= 0.08 ? (gap > 0 ? '#3fb950' : '#f85149') : '#8b949e';

        const cs = d.candle_signal || 0;
        const csEl = document.getElementById('candle-sig');
        csEl.textContent = cs > 0 ? '+' + cs.toFixed(2) : cs.toFixed(2);
        csEl.style.color = cs > 0.1 ? '#3fb950' : cs < -0.1 ? '#f85149' : '#8b949e';

        const ob = d.ob_imbalance;
        const obEl = document.getElementById('ob-imb');
        if (ob != null) {
          obEl.textContent = (ob >= 0 ? '+' : '') + (ob * 100).toFixed(0) + '%';
          obEl.style.color = ob > 0.30 ? '#3fb950' : ob < -0.30 ? '#f85149' : '#8b949e';
        }
        const polyOb = d.poly_ob_imbalance;
        const polyObEl = document.getElementById('poly-ob-imb');
        if (polyObEl && polyOb != null) {
          const polyObWall = d.poly_ob_wall || false;
          polyObEl.textContent = (polyOb >= 0 ? '+' : '') + (polyOb * 100).toFixed(0) + '%' + (polyObWall ? ' 🧱' : '');
          polyObEl.style.color = polyOb > 0.20 ? '#3fb950' : polyOb < -0.20 ? '#f85149' : '#8b949e';
        }
        document.getElementById('trades-today').textContent = d.trades_today || 0;

        const pnl = d.pnl_summary || {};
        const totalPnl = pnl.total_pnl || 0;
        const totalEl = document.getElementById('total-pnl');
        totalEl.textContent = (totalPnl >= 0 ? '+$' : '-$') + Math.abs(totalPnl).toFixed(2);
        totalEl.style.color = totalPnl > 0 ? '#3fb950' : totalPnl < 0 ? '#f85149' : '#8b949e';
        const wr = pnl.win_rate;
        const wrEl = document.getElementById('win-rate');
        wrEl.textContent = wr != null ? (wr * 100).toFixed(0) + '%' : '—';
        wrEl.style.color = wr >= 0.5 ? '#3fb950' : wr != null ? '#f85149' : '#8b949e';
        document.getElementById('wins').textContent     = pnl.wins     ?? '—';

        // ── Average Risk-Reward Ratio ─────────────────────────────────────────
        const rr       = pnl.risk_reward;
        const rrEl     = document.getElementById('risk-reward');
        const rrDetail = document.getElementById('rr-detail');
        const rrCell   = document.getElementById('rr-cell');
        if (rr != null) {
          rrEl.textContent = rr.toFixed(2) + 'x';
          if (rr < 1.0) {
            rrEl.style.color        = '#f85149';           // rojo — insostenible
            rrCell.style.background = '#1a0a0a';
            rrCell.style.border     = '1px solid #4a1c1c';
            rrDetail.textContent    = '⚠ < 1.0 insostenible';
            rrDetail.style.color    = '#f85149';
          } else if (rr < 1.5) {
            rrEl.style.color        = '#d29922';           // amarillo — ajustado
            rrCell.style.background = '';
            rrCell.style.border     = '';
            rrDetail.textContent    = `+$${(pnl.avg_win||0).toFixed(2)} / -$${(pnl.avg_loss||0).toFixed(2)}`;
            rrDetail.style.color    = '#8b949e';
          } else {
            rrEl.style.color        = '#3fb950';           // green — healthy
            rrCell.style.background = '';
            rrCell.style.border     = '';
            rrDetail.textContent    = `+$${(pnl.avg_win||0).toFixed(2)} / -$${(pnl.avg_loss||0).toFixed(2)}`;
            rrDetail.style.color    = '#8b949e';
          }
        } else {
          rrEl.textContent     = '—';
          rrDetail.textContent = 'no data';
        }

        // ── Asymmetry alert ───────────────────────────────────────────────────
        // CRITICAL ASYMMETRY: WR < 50% AND R/R < 1.2 → losses exceed wins.
        // Healthy system: R/R ≥ 1.2 (independent of WR).
        const alertEl  = document.getElementById('asymmetry-alert');
        const okEl     = document.getElementById('asymmetry-ok');
        const wrCellEl = document.getElementById('wr-cell');
        const critAsym = wr != null && rr != null && wr < 0.50 && rr < 1.2;
        const healthy  = rr != null && rr >= 1.2;
        if (alertEl)  alertEl.style.display     = critAsym ? 'block' : 'none';
        if (okEl)     okEl.style.display         = (!critAsym && healthy) ? 'block' : 'none';
        if (wrCellEl) {
          wrCellEl.style.border     = critAsym ? '2px solid #d29922' : '';
          wrCellEl.style.background = critAsym ? '#2c1500' : '';
          wrCellEl.style.borderRadius = critAsym ? '8px' : '';
        }

        document.getElementById('losses').textContent   = pnl.losses   ?? '—';
        document.getElementById('resolved').textContent = pnl.resolved ?? '—';

        // Signal breakdown
        const fmtWR = s => {
          if (!s || s.wr == null) return '—';
          const pct = (s.wr * 100).toFixed(0) + '%';
          const n   = `<span style="font-size:10px;color:#8b949e">(${s.wins}W/${s.losses}L)</span>`;
          return `<span style="color:${s.wr >= .5 ? '#3fb950' : '#f85149'}">${pct}</span><br>${n}`;
        };
        const by_side = pnl.by_side || {};
        const by_gap  = pnl.by_gap  || {};
        document.getElementById('wr-yes').innerHTML    = fmtWR(by_side.YES);
        document.getElementById('wr-no').innerHTML     = fmtWR(by_side.NO);
        document.getElementById('wr-gap-sm').innerHTML = fmtWR(by_gap['10-15%']);
        document.getElementById('wr-gap-md').innerHTML = fmtWR(by_gap['15-25%']);
        document.getElementById('wr-gap-lg').innerHTML = fmtWR(by_gap['25%+']);
        const streak = d.consec_losses ?? 0;
        const streakEl = document.getElementById('loss-streak');
        streakEl.innerHTML = `<span style="color:${streak >= 2 ? '#f85149' : streak === 1 ? '#d29922' : '#3fb950'}">${streak}</span>`;

        const resolvedTrades = (d.recent_trades || []).slice().reverse();

        // Fetch open BTC5M positions and prepend as PENDING rows
        let pendingRows = [];
        try {
          const pr = await fetch('/api/positions');
          const positions = await pr.json();
          const pending = positions.filter(p => p.tag === 'BTC5M-STRAT');
          pendingRows = pending.map(p => {
            const sideCls = p.side === 'YES' ? 'b-green' : 'b-red';
            const ts = p.timestamp ? p.timestamp.substring(11,19) : '—';
            const tgt    = p.btc_target
              ? '$' + p.btc_target.toLocaleString(undefined,{maximumFractionDigits:0})
              : '<span style="color:#d29922;font-size:11px" title="Waiting for Chainlink oracle to set priceToBeat (~updates every 2 min)">fetching...</span>';
            const potWin = p.shares ? '+$' + (p.shares - p.usdc).toFixed(2) : '—';
            const eGap   = (p.btc_price_entry && p.btc_target)
              ? (() => { const g = p.btc_price_entry - p.btc_target; const s = g >= 0 ? '+$' : '-$'; const c = g >= 0 ? 'green' : 'red'; return `<span class="${c}">${s}${Math.abs(g).toFixed(0)}</span>`; })()
              : '—';
            return `<tr style="opacity:0.7;border-left:3px solid #d29922">
              <td class="gray" style="white-space:nowrap">${ts}</td>
              <td class="gray" style="font-size:12px">${(p.market || '').substring(0,38)}</td>
              <td><span class="badge ${sideCls}">${p.side || '—'}</span></td>
              <td>$${(p.usdc || 0).toFixed(2)}</td>
              <td>${eGap}</td>
              <td class="gold" style="font-weight:600">${tgt}</td>
              <td class="gray">—</td>
              <td class="gray">—</td>
              <td class="gold">${potWin}</td>
              <td class="gold" style="font-weight:600">⏳ PENDING</td>
            </tr>`;
          });
        } catch(e) {}

        const tbody = document.getElementById('trades-tbody');
        const allRows = pendingRows.concat(resolvedTrades.map(t => {
            const pnl     = t.pnl || 0;
            const pnlStr  = (pnl >= 0 ? '+$' : '-$') + Math.abs(pnl).toFixed(2);
            const pnlCls  = pnl > 0 ? 'green' : pnl < 0 ? 'red' : 'gray';
            const sideCls = t.side === 'YES' ? 'b-green' : 'b-red';
            const target  = t.btc_target
              ? '$' + t.btc_target.toLocaleString(undefined,{maximumFractionDigits:0})
              : '<span style="color:#6e7681;font-size:11px" title="Chainlink oracle did not set priceToBeat before market resolved">oracle N/A</span>';
            const exit_   = t.btc_exit  ? '$' + t.btc_exit.toLocaleString(undefined,{maximumFractionDigits:0})  : '—';
            const move    = t.btc_move != null && t.btc_move !== 0
              ? (t.btc_move > 0 ? '+$' : '-$') + Math.abs(t.btc_move).toFixed(0)
              : '—';
            const moveCls = (t.btc_move || 0) > 0 ? 'green' : (t.btc_move || 0) < 0 ? 'red' : 'gray';
            const result  = pnl > 0 ? '✓ WIN' : pnl < 0 ? '✗ LOSS' : '—';
            const resCls  = pnl > 0 ? 'green' : pnl < 0 ? 'red' : 'gray';
            const eGap    = (t.btc_entry && t.btc_target)
              ? (() => { const g = t.btc_entry - t.btc_target; const s = g >= 0 ? '+$' : '-$'; const c = g >= 0 ? 'green' : 'red'; return `<span class="${c}">${s}${Math.abs(g).toFixed(0)}</span>`; })()
              : '—';
            const sigId = 'sig-' + Math.random().toString(36).slice(2);
            const sig = t.signals || {};
            const hasSig = Object.keys(sig).length > 0;
            const sigRow = hasSig ? `<tr id="${sigId}" style="display:none;background:#161b22">
              <td colspan="10" style="padding:8px 12px;font-size:12px;color:#8b949e">
                <div style="display:flex;flex-wrap:wrap;gap:8px 20px">
                  <span>GAP <b style="color:${(sig.gap||0)>=0?'#3fb950':'#f85149'}">${((sig.gap||0)*100).toFixed(1)}%</b></span>
                  <span>POLY <b style="color:#e3b341">${((sig.poly_prob||0)*100).toFixed(1)}%</b></span>
                  <span>IMPLIED <b style="color:#58a6ff">${((sig.implied||0)*100).toFixed(1)}%</b></span>
                  <span>OB <b style="color:${(sig.ob_imb||0)>=0?'#3fb950':'#f85149'}">${((sig.ob_imb||0)*100).toFixed(0)}%</b></span>
                  <span>POLY OB <b style="color:${(sig.poly_ob_imb||0)>=0?'#3fb950':'#f85149'}">${((sig.poly_ob_imb||0)*100).toFixed(0)}%</b></span>
                  <span>CANDLE <b style="color:${(sig.candle||0)>=0?'#3fb950':'#f85149'}">${(sig.candle||0).toFixed(3)}</b></span>
                  <span>MOM <b>${(sig.momentum||0).toFixed(4)}</b></span>
                  <span>TREND <b>${(sig.trend_5m||0).toFixed(2)}</b></span>
                  <span>CL <b>${(sig.chainlink||0).toFixed(3)}</b></span>
                  <span>BN DIV <b style="color:${(sig.binance_div||0)>=0?'#f0883e':'#f85149'}">${(sig.binance_div||0).toFixed(3)}</b></span>
                  <span>FLOW <b>${(sig.flow_imb||0).toFixed(3)}</b></span>
                  <span>BTC <b class="gray">$${(sig.btc_price||0).toLocaleString()}</b></span>
                  <span>SECS <b class="gray">${sig.secs_left||'—'}</b></span>
                </div>
              </td>
            </tr>` : '';
            return `<tr style="cursor:${hasSig?'pointer':'default'}" ${hasSig?`onclick="const r=document.getElementById('${sigId}');if(r)r.style.display=r.style.display==='none'?'table-row':'none'"`:''}">
              <td class="gray" style="white-space:nowrap">${t.time || '—'}</td>
              <td class="gray" style="font-size:12px">${(t.market || '').substring(0,38)}</td>
              <td><span class="badge ${sideCls}">${t.side || '—'}</span></td>
              <td>$${(t.bet || 0).toFixed(2)}</td>
              <td>${eGap}</td>
              <td class="gold" style="font-weight:600">${target}</td>
              <td class="gray">${exit_}</td>
              <td class="${moveCls}" style="font-weight:600">${move}</td>
              <td class="${pnlCls}" style="font-weight:700">${pnlStr}</td>
              <td class="${resCls}" style="font-weight:600">${result}${hasSig?' <span style="color:#8b949e;font-size:10px">▼</span>':''}</td>
            </tr>${sigRow}`;
        }));
        if (!allRows.length) {
          tbody.innerHTML = '<tr><td colspan="10" class="no-data">No trades yet — waiting for signals...</td></tr>';
        } else {
          tbody.innerHTML = allRows.join('');
        }
      } catch(e) {
        document.getElementById('dot').className = 'dot offline';
        document.getElementById('last-update').textContent = 'Connection error';
      }
    }

    async function loadOpenPosition() {
      try {
        const r = await fetch('/api/positions');
        const positions = await r.json();
        const btc5m = positions.filter(p => p.tag === 'BTC5M-STRAT');
        const card = document.getElementById('open-pos-card');
        const body = document.getElementById('open-pos-body');
        if (!btc5m.length) { card.style.display = 'none'; return; }
        card.style.display = 'block';
        const pos = btc5m[btc5m.length - 1];
        const sideCls = pos.side === 'YES' ? 'green' : 'red';
        const pnlPct  = pos.pnl_pct != null ? (pos.pnl_pct * 100).toFixed(1) + '%' : 'pending';
        const curVwap = pos.current_price ? '$' + pos.current_price.toFixed(4) : 'pending';
        const entryBtc  = pos.btc_price_entry ? '$' + pos.btc_price_entry.toLocaleString(undefined,{maximumFractionDigits:0}) : '—';
        const targetBtc = pos.btc_target ? '$' + pos.btc_target.toLocaleString(undefined,{maximumFractionDigits:0}) : '—';
        body.innerHTML = `
          <span class="gray">Market</span>  <span>${(pos.market || '').substring(0,50)}</span>
          <span class="gray">Side</span>    <span style="color:${pos.side==='YES'?'#3fb950':'#f85149'}; font-weight:700">${pos.side} — $${pos.usdc} bet</span>
          <span class="gray">Shares</span> <span>${(pos.shares||0).toFixed(2)} shares @ $${(pos.buy_price||0).toFixed(4)}</span>
          <span class="gray">BTC Entry</span> <span>${entryBtc}</span>
          <span class="gray">BTC Target</span> <span class="gold" style="font-weight:600">${targetBtc}</span>
          <span class="gray">Unrealized</span> <span style="color:${(pos.pnl_pct||0)>0?'#3fb950':'#f85149'}">${pnlPct} (VWAP ${curVwap})</span>
          <span class="gray">Status</span> <span class="gold">⏳ Waiting oracle resolution…</span>
        `;
      } catch(e) {}
    }

    async function loadLastDecision() {
      try {
        const r = await fetch('/api/decisions');
        const all = await r.json();
        const btc5m = all.filter(d => d.tag === 'BTC5M-STRAT');
        if (!btc5m.length) return;
        const last = btc5m[0];
        const card = document.getElementById('last-decision-card');
        const body = document.getElementById('last-decision-body');
        card.style.display = 'block';
        const actionColor = last.action === 'TRADE' ? '#3fb950' : '#f85149';
        const gap = last.gap || 0;
        body.innerHTML = `
          <span class="gray">Time</span>      <span>${last.time || '—'}</span>
          <span class="gray">Action</span>    <span style="color:${actionColor}; font-weight:700">${last.action}</span>
          <span class="gray">Reason</span>    <span style="color:#e6edf3">${last.reason || '—'}</span>
          <span class="gray">Market</span>    <span class="gray">${(last.market || '').substring(0,55)}</span>
          <span class="gray">Gap</span>       <span style="color:${gap>0?'#3fb950':'#f85149'}; font-weight:700">${gap > 0 ? '+' : ''}${(gap*100).toFixed(1)}%</span>
          <span class="gray">Poly/Implied</span> <span class="gray">${(last.poly_prob*100).toFixed(1)}% → ${(last.implied_prob*100).toFixed(1)}%</span>
        `;
      } catch(e) {}
    }

    async function loadOracleStatus() {
      try {
        const r = await fetch('/api/oracle');
        const d = await r.json();
        if (!d.last_check) return;
        const ts = new Date(d.last_check);
        const secAgo = Math.round((Date.now() - ts.getTime()) / 1000);
        const lastEl = document.getElementById('oracle-last');
        lastEl.textContent = ts.toLocaleTimeString() + ` (${secAgo}s ago)`;
        lastEl.style.color = secAgo > 30 ? '#f85149' : '#3fb950';
        document.getElementById('oracle-open').textContent = d.positions_open ?? '—';
        const resEl = document.getElementById('oracle-resolved');
        resEl.textContent = d.resolved_this_scan
          ? `${d.resolved_this_scan} — ${(d.resolved_markets || []).join(', ').substring(0,60)}`
          : '0';
        resEl.style.color = d.resolved_this_scan > 0 ? '#3fb950' : '#8b949e';
        document.getElementById('oracle-next').textContent = `~${d.next_check_sec}s`;
      } catch(e) {}
    }

    // ── SSE: tiempo real desde status_5min.json ────────────────────────────────
    let _sse = null;
    let _sseOk = false;
    let _countdownId = null;
    let _endTs = null;
    let _lastDataTs = 0;   // ms timestamp of last successful SSE data event

    function startCountdown() {
      if (_countdownId) clearInterval(_countdownId);
      _countdownId = setInterval(() => {
        if (!_endTs) return;
        const secs = Math.max(0, _endTs - Date.now() / 1000);
        const el = document.getElementById('secs-left');
        const fill = document.getElementById('timer-fill');
        if (el) el.textContent = Math.round(secs);
        if (fill) {
          fill.style.width = Math.min(100, Math.max(0, (300 - secs) / 300 * 100)) + '%';
          fill.style.background = secs < 30 ? '#f85149' : secs < 90 ? '#e3b341' : '#3fb950';
        }
        if (secs === 0) _endTs = null;
      }, 100);
    }

    function startSSE() {
      if (_sse) _sse.close();
      _sse = new EventSource('/api/stream/btc5min');
      _sse.onopen = () => { _sseOk = true; };
      _sse.onmessage = (e) => {
        _lastDataTs = Date.now();
        const d = JSON.parse(e.data);
        // Patch market_end_ts into refresh via global — refresh() reads it
        if (d.market_end_ts) { _endTs = d.market_end_ts; startCountdown(); }
        else _endTs = null;
        // Apply all DOM updates by feeding data through existing refresh() logic
        _applyData(d);
      };
      _sse.onerror = () => {
        _sseOk = false;
        _sse.close();
        setTimeout(startSSE, 4000);   // reconnect on error
      };
    }

    // _applyData: calls refresh() with injected data instead of fetching
    async function _applyData(d) {
      const _orig = window.fetch;
      window.fetch = (url) => {
        if (url === '/api/status5min') return Promise.resolve({ json: () => Promise.resolve(d) });
        return _orig(url);
      };
      await refresh();
      window.fetch = _orig;
    }

    // ── Startup ───────────────────────────────────────────────────────────────
    startSSE();
    loadLastDecision();
    loadOpenPosition();
    loadOracleStatus();
    startCountdown();                         // smooth 100ms local timer

    // Polling fallback: if SSE hasn't delivered a data event in 5s, poll live
    // snapshot directly. Guarantees ≤7s staleness even if SSE proxy buffers.
    setInterval(async () => {
      if (Date.now() - _lastDataTs < 5000) return;  // SSE is fresh — skip
      try {
        const r = await fetch('/api/btc5min/live');
        const d = await r.json();
        if (!d.error) { _lastDataTs = Date.now(); _applyData(d); }
      } catch(e) {}
    }, 2000);
    setInterval(loadLastDecision, 5000);
    setInterval(loadOpenPosition, 10000);
    setInterval(loadOracleStatus, 15000);
    setInterval(loadPolyActivity, 30000);

    // ── Cleanup al navegar a otra pestaña ────────────────────────────────────
    window.addEventListener('pagehide', () => {
      if (_sse) { _sse.close(); _sse = null; }
      if (_countdownId) { clearInterval(_countdownId); _countdownId = null; }
    });

    async function loadPolyActivity() {
      try {
        const r = await fetch('/api/polymarket_activity');
        const d = await r.json();
        const items = d.items || [];
        const tbody = document.getElementById('poly-activity-tbody');
        if (!items.length) { tbody.innerHTML = '<tr><td colspan="7" class="no-data">No activity found</td></tr>'; return; }
        tbody.innerHTML = items.slice(0, 15).map(t => {
          const ts = t.timestamp ? new Date(t.timestamp * 1000).toLocaleTimeString() : '—';
          const typ = t.type || '—';
          const typCls = typ === 'REDEEM' ? 'green' : 'gray';
          const side = t.side || '—';
          const outcome = t.outcome || '—';
          const outCls = outcome === 'Up' ? 'green' : outcome === 'Down' ? 'red' : 'gray';
          const shares = t.size != null ? parseFloat(t.size).toFixed(2) : '—';
          const price = t.price != null ? (parseFloat(t.price) * 100).toFixed(1) + '¢' : '—';
          const usd = t.usdcSize != null ? '$' + parseFloat(t.usdcSize).toFixed(2) : (t.size ? '$' + parseFloat(t.size).toFixed(2) : '—');
          return `<tr>
            <td class="gray">${ts}</td>
            <td class="${typCls}" style="font-weight:600">${typ}</td>
            <td class="gray">${side}</td>
            <td class="${outCls}">${outcome}</td>
            <td class="gray">${shares}</td>
            <td class="gray">${price}</td>
            <td style="font-weight:600">${usd}</td>
          </tr>`;
        }).join('');
      } catch(e) {}
    }

    async function syncPnL() {
      const btn = document.getElementById('sync-pnl-btn');
      const status = document.getElementById('sync-status');
      btn.disabled = true;
      btn.textContent = '⟳ Syncing...';
      status.textContent = '';
      try {
        const r = await fetch('/api/sync_pnl', { method: 'POST' });
        const d = await r.json();
        if (d.success) {
          status.textContent = `✓ Synced — CLOB balance: $${d.balance.toFixed(4)} USDC`;
          status.style.color = '#3fb950';
        } else {
          status.textContent = `✗ Error: ${d.error}`;
          status.style.color = '#f85149';
        }
      } catch(e) {
        status.textContent = `✗ Network error`;
        status.style.color = '#f85149';
      }
      btn.disabled = false;
      btn.textContent = '⟳ Sync PnL';
    }

    loadPolyActivity();
  </script>
</body>
</html>"""


LOGS_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Decision Log - Polymarket Bot</title>
  <style>
    * { box-sizing:border-box; margin:0; padding:0; }
    body { background:#0d1117; color:#e6edf3; font-family:'Segoe UI',system-ui,sans-serif; padding:20px; font-size:15px; }
    .header { display:flex; align-items:center; gap:14px; padding:16px 22px; background:#161b22; border:1px solid #30363d; border-radius:10px; margin-bottom:16px; }
    .dot { width:13px; height:13px; border-radius:50%; background:#3fb950; flex-shrink:0; box-shadow:0 0 8px #3fb950aa; animation:pulse 2s infinite; }
    @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.5} }
    .header-title { font-size:22px; font-weight:700; }
    .header-nav { margin-left:20px; display:flex; gap:15px; }
    .nav-link { color:#58a6ff; text-decoration:none; font-size:14px; font-weight:600; }
    .nav-link:hover { text-decoration:underline; }
    .header-update { margin-left:auto; font-size:13px; color:#8b949e; }
    .card { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:20px; }
    .card-title { font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:1.2px; margin-bottom:14px; color:#c9d1d9; display:flex; justify-content:space-between; align-items:center; }
    .filters { display:flex; gap:8px; margin-bottom:14px; }
    .f-btn { background:#21262d; border:1px solid #30363d; color:#c9d1d9; padding:5px 14px; border-radius:6px; font-size:13px; cursor:pointer; }
    .f-btn:hover { background:#30363d; }
    .f-btn.active { background:#1f3a5f; color:#79c0ff; border-color:#1a3a50; }
    table { width:100%; border-collapse:collapse; font-size:13px; }
    th { text-align:left; padding:9px 12px; color:#c9d1d9; border-bottom:1px solid #21262d; font-weight:600; font-size:11px; text-transform:uppercase; letter-spacing:.5px; }
    td { padding:8px 12px; border-bottom:1px solid #1c2128; vertical-align:middle; }
    tr:hover td { background:#1c2128; }
    .no-data { text-align:center; padding:32px; color:#8b949e; }
    .badge { display:inline-block; padding:2px 9px; border-radius:4px; font-size:11px; font-weight:700; }
    .b-trade { background:#0d2c0d; color:#3fb950; border:1px solid #1f4d1f; }
    .b-skip  { background:#2c0d0d; color:#f85149; border:1px solid #4a1c1c; }
    .b-block { background:#2c200a; color:#e3b341; border:1px solid #4a3a10; }
    .tag-pill { display:inline-block; background:#0d1f2c; color:#79c0ff; padding:2px 8px; border-radius:12px; font-size:11px; border:1px solid #1a3a50; }
    .green { color:#3fb950; } .red { color:#f85149; } .gray { color:#8b949e; }
    .count-badge { background:#21262d; color:#e6edf3; padding:2px 10px; border-radius:12px; font-size:12px; }
  </style>
</head>
<body>
  <div class="header">
    <div class="dot"></div>
    <div class="header-title">Polymarket Bot</div>
    <div class="header-nav">
      <a href="/" class="nav-link">Dashboard</a>
      <a href="/news" class="nav-link">News Hub 🗞️</a>
      <a href="/intelligence" class="nav-link">Intelligence Hub 🧠</a>
      <a href="/btc5min" class="nav-link">BTC 5-Min ⚡</a>
      <a href="/markets" class="nav-link">Markets 🎯</a>
      <a href="/trades" class="nav-link">Trades 📊</a>
      <a href="/history" class="nav-link">History 📅</a>
      <a href="/errors" class="nav-link">Error Log 🔴</a>
      <a href="/logs" class="nav-link" style="color:#e6edf3; border-bottom:2px solid #58a6ff;">Decision Log 📋</a>
    </div>
    <div class="header-update" id="last-update">—</div>
  </div>

  <div class="card">
    <div class="card-title">
      <span>Trade Decision Log <span class="count-badge" id="total-count">0</span></span>
      <span style="font-size:12px; color:#8b949e; font-weight:400">Last 500 decisions — newest first</span>
    </div>
    <div class="filters">
      <button class="f-btn active" id="f-all"   onclick="setFilter('all')">All</button>
      <button class="f-btn"        id="f-trade" onclick="setFilter('TRADE')">Trades ✓</button>
      <button class="f-btn"        id="f-skip"  onclick="setFilter('SKIP')">Skips ✗</button>
    </div>
    <table>
      <thead>
        <tr>
          <th>Time</th>
          <th>Strategy</th>
          <th>Action</th>
          <th>Reason</th>
          <th>Market</th>
          <th>Gap</th>
          <th>Poly</th>
          <th>Implied</th>
        </tr>
      </thead>
      <tbody id="log-tbody">
        <tr><td colspan="8" class="no-data">Loading...</td></tr>
      </tbody>
    </table>
  </div>

  <script>
    let allData = [];
    let activeFilter = 'all';

    function setFilter(f) {
      activeFilter = f;
      ['all','trade','skip'].forEach(x => document.getElementById('f-' + x).classList.toggle('active', f.toLowerCase() === x));
      renderTable();
    }

    function fmtPct(n) { return n == null ? '—' : (n * 100).toFixed(1) + '%'; }
    function fmtGap(n) { return n == null ? '—' : (n > 0 ? '+' : '') + (n * 100).toFixed(1) + '%'; }

    function renderTable() {
      const filtered = activeFilter === 'all' ? allData : allData.filter(d => d.action === activeFilter);
      document.getElementById('total-count').textContent = filtered.length;
      const tbody = document.getElementById('log-tbody');
      if (!filtered.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="no-data">No decisions recorded yet</td></tr>';
        return;
      }
      tbody.innerHTML = filtered.map(d => {
        const actionCls = d.action === 'TRADE' ? 'b-trade' : d.action === 'BLOCK' ? 'b-block' : 'b-skip';
        const gap = d.gap || 0;
        const gapCls = gap > 0 ? 'green' : gap < 0 ? 'red' : 'gray';
        return `<tr>
          <td class="gray" style="white-space:nowrap">${d.time || '—'}</td>
          <td><span class="tag-pill">${(d.tag || '—').replace('-STRAT','')}</span></td>
          <td><span class="badge ${actionCls}">${d.action || '—'}</span></td>
          <td style="color:#c9d1d9; max-width:280px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap" title="${d.reason || ''}">${d.reason || '—'}</td>
          <td class="gray" style="max-width:200px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap" title="${d.market || ''}">${(d.market || '—').substring(0,40)}</td>
          <td class="${gapCls}" style="font-weight:600">${fmtGap(d.gap)}</td>
          <td class="gray">${fmtPct(d.poly_prob)}</td>
          <td class="gray">${fmtPct(d.implied_prob)}</td>
        </tr>`;
      }).join('');
    }

    async function refresh() {
      try {
        const r = await fetch('/api/decisions');
        allData = await r.json();
        document.getElementById('last-update').textContent = 'Updated ' + new Date().toLocaleTimeString();
        renderTable();
      } catch(e) {
        document.getElementById('last-update').textContent = 'Connection error';
      }
    }

    refresh();
    setInterval(refresh, 5000);
  </script>
</body>
</html>"""


NEWS_HUB_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>News Hub - Polymarket Bot</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: #0d1117; color: #e6edf3; font-family: 'Segoe UI', system-ui, sans-serif; padding: 20px; }
    .header { display: flex; align-items: center; gap: 14px; padding: 16px 22px; background: #161b22; border: 1px solid #30363d; border-radius: 10px; margin-bottom: 24px; }
    .header-title { font-size: 22px; font-weight: 700; }
    .header-nav { margin-left: 20px; display: flex; gap: 15px; }
    .nav-link { color: #58a6ff; text-decoration: none; font-size: 14px; font-weight: 600; }
    .nav-link:hover { text-decoration: underline; }
    .card { background: #161b22; border: 1px solid #30363d; border-radius: 10px; padding: 24px; }
    .card-title { font-size: 11px; font-weight: 700; color: #e6edf3; text-transform: uppercase; letter-spacing: 1.2px; margin-bottom: 20px; }
    .news-item { display: flex; gap: 16px; padding: 16px 0; border-bottom: 1px solid #30363d; }
    .news-time { font-size: 12px; color: #8b949e; min-width: 90px; line-height: 1.4; }
    .news-time .pub-age { display: block; font-size: 11px; color: #484f58; margin-top: 2px; }
    .news-content { flex: 1; }
    .news-headline { font-size: 15px; font-weight: 600; margin-bottom: 4px; color: #e6edf3; display: block; }
    a.news-headline { text-decoration: none; transition: color 0.2s; }
    a.news-headline:hover { color: #58a6ff; text-decoration: underline; }
    .news-meta { font-size: 12px; color: #8b949e; }
    .impact-high { color: #f85149; font-weight: bold; }
    .pg-btn { background: #21262d; border: 1px solid #30363d; color: #c9d1d9; padding: 6px 12px; border-radius: 6px; cursor: pointer; font-size: 13px; }
    .pg-btn:hover { background: #30363d; }
    .pg-btn:disabled { opacity: 0.5; cursor: not-allowed; }
    .filter-btn.active-filter { background: #1f6feb; border-color: #388bfd; color: white; }
    .source-pills { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
    .src-pill { background: #21262d; border: 1px solid #30363d; color: #8b949e; padding: 3px 10px; border-radius: 20px; font-size: 12px; cursor: pointer; }
    .src-pill:hover { border-color: #58a6ff; color: #58a6ff; }
    .src-pill.active-source { background: #0d419d; border-color: #388bfd; color: #e6edf3; }
  </style>
</head>
<body>
  <div class="header">
    <div class="header-title">Polymarket Bot</div>
    <div class="header-nav">
      <a href="/" class="nav-link">Dashboard</a>
      <a href="/news" class="nav-link" style="color: #e6edf3; border-bottom: 2px solid #58a6ff;">News Hub 🗞️</a>
      <a href="/intelligence" class="nav-link">Intelligence Hub 🧠</a>
      <a href="/btc5min" class="nav-link">BTC 5-Min ⚡</a>
      <a href="/markets" class="nav-link">Markets 🎯</a>
      <a href="/trades" class="nav-link">Trades 📊</a>
      <a href="/history" class="nav-link">History 📅</a>
      <a href="/errors" class="nav-link">Error Log 🔴</a>
      <a href="/logs" class="nav-link">Decision Log 📋</a>
    </div>
  </div>

  <div class="card">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
      <div class="card-title" style="margin-bottom:0">Global News Stream</div>
      <div style="display:flex; gap:8px">
        <button class="pg-btn filter-btn active-filter" id="f-all" onclick="setFilter('all')">ALL</button>
        <button class="pg-btn filter-btn" id="f-fresh" onclick="setFilter('fresh')">🟢 FRESH</button>
        <button class="pg-btn filter-btn" id="f-high" onclick="setFilter('high')">⚡ HIGH IMPACT</button>
      </div>
    </div>
    <div class="source-pills" id="source-pills"></div>
    <div id="news-list" style="margin-top:16px">
      <p class="gray">Loading news...</p>
    </div>
    <div style="margin-top:24px; display:flex; justify-content:center; align-items:center; gap:16px">
      <button class="pg-btn" id="btn-prev" onclick="changePage(-1)">← Prev</button>
      <span id="page-info" class="gray">Page 1</span>
      <button class="pg-btn" id="btn-next" onclick="changePage(1)">Next →</button>
    </div>
  </div>

  <script>
    let currentPage = 1;
    let currentFilter = 'all';
    let currentSource = '';

    function setFilter(f) {
      currentFilter = f;
      document.getElementById('f-all').classList.toggle('active-filter', f === 'all');
      document.getElementById('f-fresh').classList.toggle('active-filter', f === 'fresh');
      document.getElementById('f-high').classList.toggle('active-filter', f === 'high');
      loadNews(1);
    }

    function setSource(s) {
      currentSource = (currentSource === s) ? '' : s;
      document.querySelectorAll('.src-pill').forEach(p => {
        p.classList.toggle('active-source', p.dataset.src === currentSource);
      });
      loadNews(1);
    }

    function fmtLocalTime(isoStr) {
      if (!isoStr) return '—';
      const d = new Date(isoStr);
      if (isNaN(d)) return '—';
      return d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
    }

    function renderSourcePills(sources) {
      const container = document.getElementById('source-pills');
      if (!sources || !sources.length) { container.innerHTML = ''; return; }
      container.innerHTML = sources.map(s =>
        `<span class="src-pill${currentSource === s ? ' active-source' : ''}" data-src="${s}" onclick="setSource('${s}')">${s}${currentSource === s ? ' ×' : ''}</span>`
      ).join('');
    }

    async function loadNews(page) {
      currentPage = page;
      const params = new URLSearchParams({page, filter: currentFilter});
      if (currentSource) params.set('source', currentSource);
      const res = await fetch('/api/news?' + params);
      const data = await res.json();

      renderSourcePills(data.sources || []);

      const list = document.getElementById('news-list');
      if (!data.items || data.items.length === 0) {
        list.innerHTML = '<p class="gray">No news to show.</p>';
        document.getElementById('page-info').innerText = 'Page 1 of 1';
        document.getElementById('btn-prev').disabled = true;
        document.getElementById('btn-next').disabled = true;
        return;
      }

      list.innerHTML = data.items.map(n => {
        const localTime = fmtLocalTime(n.ts);
        const isStale = n.pub_age_min != null && n.pub_age_min > 15;
        const pubAge = n.pub_age_min != null
          ? `<span class="pub-age" style="${isStale ? 'color:#666;' : ''}">${n.pub_age_min}min old</span>` : '';
        const headlineInner = `${n.high_impact ? '⚡ ' : ''}${n.title}`;
        const headlineColor = isStale ? '#666' : '#58a6ff';
        const headline = n.url
          ? `<a href="${n.url}" target="_blank" class="news-headline" style="color:${headlineColor};">${headlineInner}</a>`
          : `<div class="news-headline" style="color:${headlineColor};">${headlineInner}</div>`;
        return `
          <div class="news-item" style="${isStale ? 'opacity:0.45;' : ''}">
            <div class="news-time">${localTime}${pubAge}</div>
            <div class="news-content">
              ${headline}
              <div class="news-meta">
                ${n.source} |
                <span class="${n.high_impact ? 'impact-high' : ''}">${n.high_impact ? '⚡ ALTO' : 'Normal'}</span>
              </div>
            </div>
          </div>
        `;
      }).join('');

      document.getElementById('page-info').innerText = `Page ${data.page} of ${data.pages}`;
      document.getElementById('btn-prev').disabled = data.page <= 1;
      document.getElementById('btn-next').disabled = data.page >= data.pages;
    }

    function changePage(delta) {
      loadNews(currentPage + delta);
    }

    loadNews(1);
    setInterval(() => { if(currentPage === 1) loadNews(1); }, 15000);
  </script>
</body>
</html>"""


# ── API routes ────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template_string(HTML)


@app.route("/intelligence")
def intelligence():
    return render_template_string(INTELLIGENCE_HTML)


@app.route("/news")
def news_hub():
    return render_template_string(NEWS_HUB_HTML)


@app.route("/btc5min")
def btc5min():
    return render_template_string(BTC5MIN_HTML)


@app.route("/logs")
def logs_view():
    return render_template_string(LOGS_HTML)


@app.route("/api/errors")
def api_errors():
    path = os.path.join("logs", "errors.jsonl")
    try:
        rows = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                try: rows.append(json.loads(line.strip()))
                except: pass
        return jsonify(rows[-200:])
    except FileNotFoundError:
        return jsonify([])
    except Exception as e:
        return jsonify({"error": str(e)})

@app.route("/api/errors/clear", methods=["POST"])
def api_errors_clear():
    path = os.path.join("logs", "errors.jsonl")
    try:
        open(path, "w").close()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/decisions")
def api_decisions():
    path = os.path.join("logs", "decisions.jsonl")
    try:
        records = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    records.append(json.loads(line.strip()))
                except Exception:
                    pass
        records.reverse()   # newest first
        return jsonify(records[:500])
    except FileNotFoundError:
        return jsonify([])
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/status5min")
def api_status5min():
    path = os.path.join("logs", "status_5min.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        ts  = datetime.fromisoformat(data["timestamp"])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - ts).total_seconds()
        data["stale"]   = age > 30
        data["age_sec"] = int(age)
        # Merge recent_trades from resolved_trades.jsonl so they survive daily resets
        resolved_path = os.path.join("logs", "resolved_trades.jsonl")
        if os.path.exists(resolved_path):
            try:
                all_resolved = []
                with open(resolved_path, encoding="utf-8-sig") as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            try:
                                all_resolved.append(json.loads(line))
                            except Exception:
                                pass
                if all_resolved:
                    data["recent_trades"] = all_resolved[-20:]
            except Exception:
                pass
        return jsonify(data)
    except FileNotFoundError:
        return jsonify({"error": "status_5min.json not found — is the bot running?", "stale": True})
    except Exception as e:
        return jsonify({"error": str(e), "stale": True})


@app.route("/api/stream/btc5min")
def api_stream_btc5min():
    """
    Proxy the live-state SSE from the bot process (port 5001).
    Falls back to polling status_5min.json if the bot SSE isn't available.
    """
    import urllib.request, urllib.error, time as _t

    def _proxy_gen():
        try:
            req = urllib.request.urlopen("http://127.0.0.1:5001/stream", timeout=3)
            while True:
                line = req.readline()
                if not line:
                    break
                yield line.decode("utf-8")
        except Exception:
            # Fallback: poll status_5min.json if bot mini-server isn't up yet
            path = os.path.join("logs", "status_5min.json")
            last_ts = None
            while True:
                try:
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    ts = data.get("timestamp")
                    if ts != last_ts:
                        last_ts = ts
                        yield f"data: {json.dumps(data)}\n\n"
                except Exception:
                    pass
                _t.sleep(0.5)

    from flask import stream_with_context, Response
    return Response(
        stream_with_context(_proxy_gen()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache",
                 "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


@app.route("/api/btc5min/live")
def api_btc5min_live():
    """Direct snapshot from bot's in-memory live_state (port 5001). Falls back to file."""
    import urllib.request, urllib.error
    try:
        req = urllib.request.urlopen("http://127.0.0.1:5001/snapshot", timeout=1)
        return jsonify(json.loads(req.read()))
    except Exception:
        pass
    path = os.path.join("logs", "status_5min.json")
    try:
        with open(path, encoding="utf-8") as f:
            return jsonify(json.load(f))
    except Exception:
        return jsonify({"error": "unavailable"})


@app.route("/api/status")
def api_status():
    path = os.path.join("logs", "status.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        ts = datetime.fromisoformat(data["timestamp"])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - ts).total_seconds()
        data["stale"]   = age > 90
        data["age_sec"] = int(age)
        # Show intermediate state instead of "Bot offline" during reconnect windows
        if data["stale"]:
            data["reconnecting"] = True
            for strat_status in (data.get("strategies") or {}).values():
                if any(k in str(strat_status) for k in ("RECONECTANDO", "API_SATURADA", "offline")):
                    data["stale_reason"] = "reconnecting"
                    break
            else:
                data["stale_reason"] = "no_heartbeat"
        return jsonify(data)
    except FileNotFoundError:
        return jsonify({"error": "status.json not found — is the bot running?", "stale": True})
    except Exception as e:
        return jsonify({"error": str(e), "stale": True})


@app.route("/api/history")
def api_history():
    path    = os.path.join("logs", "prob_history.jsonl")
    minutes = int(request.args.get("minutes", 0))
    try:
        lines = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    lines.append(json.loads(line.strip()))
                except Exception:
                    pass
        if minutes > 0:
            # ~12 entries/min (one every 5s); add 20% buffer
            limit = int(minutes * 12 * 1.2)
            lines = lines[-limit:]
        return jsonify(lines)
    except FileNotFoundError:
        return jsonify([])
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/news")
def api_news():
    page     = max(1, int(request.args.get("page", 1)))
    per_page = 20
    impact   = request.args.get("filter", "all").lower()  # all | high | low
    source   = request.args.get("source", "").strip()
    path     = os.path.join("logs", "news_history.jsonl")
    try:
        lines = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    lines.append(json.loads(line.strip()))
                except Exception:
                    pass
        lines.reverse()  # newest first
        if impact == "high":
            lines = [l for l in lines if l.get("high_impact")]
        elif impact == "low":
            lines = [l for l in lines if not l.get("high_impact")]
        elif impact == "fresh":
            lines = [l for l in lines if (l.get("pub_age_min") or 9999) <= 15]
        # Collect unique source names before source filter so pills persist
        _KNOWN_SOURCES = {"CoinTelegraph", "CoinDesk", "Decrypt", "Finnhub", "OnChain", "NewsAPI", "Twitter_Alpha"}
        dynamic = {l.get("source", "").split("/")[0] for l in lines if l.get("source")}
        all_sources = sorted(_KNOWN_SOURCES | dynamic)
        if source:
            lines = [l for l in lines if l.get("source", "").lower().startswith(source.lower())]
        total = len(lines)
        pages = max(1, (total + per_page - 1) // per_page)
        page  = min(page, pages)
        start = (page - 1) * per_page
        return jsonify({
            "items":   lines[start:start + per_page],
            "total":   total,
            "page":    page,
            "pages":   pages,
            "filter":  impact,
            "source":  source,
            "sources": all_sources,
        })
    except FileNotFoundError:
        return jsonify({"items": [], "total": 0, "page": 1, "pages": 1, "filter": impact, "source": source, "sources": []})
    except Exception as e:
        return jsonify({"error": str(e), "items": [], "total": 0, "page": 1, "pages": 1, "filter": impact, "source": source, "sources": []})


@app.route("/api/trades")
def api_trades():
    path = os.path.join("logs", "trades.jsonl")
    try:
        trades = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    trades.append(json.loads(line.strip()))
                except Exception:
                    pass
        return jsonify(trades[-50:])
    except FileNotFoundError:
        return jsonify([])
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/positions")
def api_positions():
    path = os.path.join("logs", "positions.json")
    try:
        with open(path, encoding="utf-8") as f:
            return jsonify(json.load(f))
    except FileNotFoundError:
        return jsonify([])
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/oracle")
def api_oracle():
    path = os.path.join("logs", "oracle_status.json")
    try:
        with open(path, encoding="utf-8") as f:
            return jsonify(json.load(f))
    except FileNotFoundError:
        return jsonify({})
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/polymarket_activity")
def api_polymarket_activity():
    """
    Uses get_trades() from CLOB to fetch real FILLED executions.
    Returns exact side, price, size and usdcSize — no estimates.
    For partial FAK/IOC orders, only records the executed fraction.
    """
    try:
        from executor import _get_clob_client
        client = _get_clob_client()
        if client is None:
            return jsonify({"error": "CLOB client unavailable — check credentials", "items": []})

        raw = client.get_trades()
        trades_raw = (raw if isinstance(raw, list)
                      else raw.get("data", []) if isinstance(raw, dict) else [])

        # States representing real execution (full or partial).
        # Filter FIRST, then take last 50 — avoids cancelled orders at the start eating the 50-record quota.
        _FILLED_STATES = {"matched", "mined", "confirmed", "filled"}
        filled_raw = [t for t in trades_raw
                      if (t.get("status") or "").lower() in _FILLED_STATES]

        items = []
        for t in filled_raw[-50:]:   # últimos 50 ejecutados
            status = (t.get("status") or "").lower()
            try:
                price = float(t.get("price", 0) or 0)
                size  = float(t.get("size",  0) or 0)   # acciones realmente ejecutadas
            except (TypeError, ValueError):
                continue

            # Para FAK/IOC parciales: size ya refleja solo la fracción ejecutada.
            # Prefiere usdcSize del SDK si el CLOB lo devuelve (incluye fees exactos);
            # fallback a price * size solo si el campo no existe (None).
            # Usa `is not None` en vez de truthy para no descartar usdcSize=0 válido.
            raw_usdc = (t.get("usdcSize") if t.get("usdcSize") is not None
                        else t.get("usdc_size") if t.get("usdc_size") is not None
                        else t.get("usdc_amount"))
            try:
                usdc_size = round(float(raw_usdc), 4) if raw_usdc is not None else round(price * size, 4)
            except (TypeError, ValueError):
                usdc_size = round(price * size, 4)   # fallback seguro si SDK devuelve string no numérico

            items.append({
                "timestamp":    t.get("created_at") or t.get("timestamp"),
                "type":         "FILL",
                "side":         t.get("side", ""),          # "BUY" | "SELL"
                "outcome":      t.get("outcome", ""),
                "size":         size,
                "price":        price,
                "usdcSize":     usdc_size,
                "status":       status,
                "condition_id": t.get("condition_id", ""),
                "order_id":     t.get("id") or t.get("order_id", ""),
            })

        return jsonify({"items": items})
    except Exception as e:
        return jsonify({"error": str(e), "items": []})


@app.route("/api/sync_pnl", methods=["POST"])
def api_sync_pnl():
    try:
        import sys as _sys
        _sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
        from executor import _get_clob_client
        from py_clob_client_v2.clob_types import BalanceAllowanceParams
        client = _get_clob_client()
        client.update_balance_allowance(BalanceAllowanceParams(asset_type="COLLATERAL"))
        bal = client.get_balance_allowance(BalanceAllowanceParams(asset_type="COLLATERAL"))
        real_balance = int(bal["balance"]) / 1e6
        bankroll_path = os.path.join("logs", "bankroll.json")
        os.makedirs("logs", exist_ok=True)
        from datetime import date
        _tmp = bankroll_path + ".tmp"
        with open(_tmp, "w", encoding="utf-8") as f:
            json.dump({"date": str(date.today()), "bankroll": round(real_balance, 6)}, f)
        os.replace(_tmp, bankroll_path)
        return jsonify({"success": True, "balance": real_balance})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route("/api/audit")
def api_audit():
    path = os.path.join("logs", "audit.json")
    try:
        with open(path, encoding="utf-8") as f:
            logs = json.load(f)
        return jsonify(logs)
    except FileNotFoundError:
        return jsonify([])
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/post-mortem-report")
def api_pm_report():
    period = request.args.get("period", "today")
    path = os.path.join("logs", f"strategic_report_{period}.json")
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return jsonify(json.load(f))
        return jsonify({})
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/post-mortem-trigger")
def api_pm_trigger():
    try:
        from src.post_mortem import PostMortemAnalyzer
        period = request.args.get("period", "today")
        analyzer = PostMortemAnalyzer()
        report = analyzer.run_audit(period=period)
        return jsonify(report)
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/session_history")
def api_session_history():
    path = os.path.join("logs", "session_history.jsonl")
    try:
        rows = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                try: rows.append(json.loads(line.strip()))
                except: pass
        # Pair starts with ends — merge start fields into end record
        sessions = []
        pending = None
        for r in rows:
            if r.get("event") == "start":
                pending = r
            elif r.get("event") == "end" and pending:
                merged = {**r,
                          "ts_start": r.get("ts_start") or pending.get("ts"),
                          "bankroll_start": r.get("bankroll_start") or pending.get("bankroll")}
                sessions.append(merged)
                pending = None
        if pending:  # session still running
            sessions.append({"event": "running", "ts_start": pending["ts"],
                              "bankroll_start": pending["bankroll"]})
        return jsonify(sessions[-30:])
    except FileNotFoundError:
        return jsonify([])
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/daily_history")
def api_daily_history():
    """Compute daily P&L summary from resolved_trades.jsonl grouped by date."""
    path = os.path.join("logs", "resolved_trades.jsonl")
    try:
        from collections import defaultdict
        days: dict = defaultdict(lambda: {"wins": 0, "losses": 0, "pnl": 0.0, "trades": 0})
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    t = json.loads(line)
                    d = t.get("date", "")
                    if not d:
                        continue
                    days[d]["trades"] += 1
                    days[d]["pnl"]    = round(days[d]["pnl"] + float(t.get("pnl", 0)), 2)
                    if t.get("win") is True:
                        days[d]["wins"] += 1
                    elif t.get("win") is False:
                        days[d]["losses"] += 1
                except Exception:
                    pass
        rows = sorted(
            [{"date": d, "btc5m": v, "bankroll_end": None} for d, v in days.items()],
            key=lambda x: x["date"]
        )
        return jsonify(rows)
    except FileNotFoundError:
        return jsonify([])
    except Exception as e:
        return jsonify({"error": str(e)})


STRATEGY_CONFIG_FILE = os.path.join("logs", "strategy_config.json")
STRATEGIES_ALL = ["BTC5M-STRAT", "BTC-STRAT", "ETH-STRAT", "SOL-STRAT", "XRP-STRAT", "MACRO-STRAT"]

def _load_strategy_config() -> dict:
    try:
        with open(STRATEGY_CONFIG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {s: True for s in STRATEGIES_ALL}

def _save_strategy_config(cfg: dict):
    os.makedirs("logs", exist_ok=True)
    tmp = STRATEGY_CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    os.replace(tmp, STRATEGY_CONFIG_FILE)

@app.route("/api/strategy/config")
def api_strategy_config():
    cfg = _load_strategy_config()
    for s in STRATEGIES_ALL:
        cfg.setdefault(s, True)
    return jsonify(cfg)

@app.route("/api/strategy/toggle", methods=["POST"])
def api_strategy_toggle():
    data = request.get_json(force=True)
    name = data.get("strategy", "")
    if name not in STRATEGIES_ALL:
        return jsonify({"error": "unknown strategy"}), 400
    cfg = _load_strategy_config()
    for s in STRATEGIES_ALL:
        cfg.setdefault(s, True)
    cfg[name] = not cfg[name]
    _save_strategy_config(cfg)
    return jsonify({"strategy": name, "enabled": cfg[name]})


@app.route("/api/resolved_trades")
def api_resolved_trades():
    path = os.path.join("logs", "resolved_trades.jsonl")
    try:
        rows = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                try: rows.append(json.loads(line.strip()))
                except Exception: pass

        # ── Summary sobre TODOS los trades resueltos (no solo los últimos 200) ──
        wins_all   = [t for t in rows if t.get("win") is True]
        losses_all = [t for t in rows if t.get("win") is False]
        win_pnls   = [t["pnl"] for t in wins_all   if t.get("pnl", 0) > 0]
        loss_pnls  = [abs(t["pnl"]) for t in losses_all if t.get("pnl", 0) < 0]
        avg_win    = round(sum(win_pnls)  / len(win_pnls),  4) if win_pnls  else 0.0
        avg_loss   = round(sum(loss_pnls) / len(loss_pnls), 4) if loss_pnls else 0.0
        rr_ratio   = round(avg_win / avg_loss, 4) if avg_loss > 0 else None
        n_resolved = len(wins_all) + len(losses_all)
        summary = {
            "wins":              len(wins_all),
            "losses":            len(losses_all),
            "win_rate":          round(len(wins_all) / n_resolved, 4) if n_resolved > 0 else None,
            "total_pnl":         round(sum(t.get("pnl", 0) for t in rows), 4),
            "avg_win":           avg_win,
            "avg_loss":          avg_loss,
            "risk_reward_ratio": rr_ratio,   # None = sin suficientes datos
        }
        return jsonify({"trades": rows[-200:], "summary": summary})
    except FileNotFoundError:
        return jsonify({"trades": [], "summary": {}})
    except Exception as e:
        return jsonify({"error": str(e), "trades": [], "summary": {}})


@app.route("/trades")
def trades_page():
    return TRADES_HTML


TRADES_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Trades — Polymarket Bot</title>
  <style>
    *{box-sizing:border-box;margin:0;padding:0}
    body{background:#0d1117;color:#e6edf3;font-family:'Segoe UI',system-ui,sans-serif;font-size:13px}
    nav{background:#161b22;border-bottom:1px solid #30363d;padding:10px 20px;display:flex;align-items:center;gap:20px}
    .nav-brand{font-weight:700;color:#3fb950;font-size:15px}
    .nav-link{color:#8b949e;text-decoration:none;font-size:13px;padding:4px 0}
    .nav-link:hover,.nav-link.active{color:#e6edf3}
    .nav-link.active{border-bottom:2px solid #58a6ff}
    .container{padding:20px;max-width:1600px;margin:0 auto}
    h2{color:#e6edf3;font-size:16px;font-weight:600;margin-bottom:14px}
    .tabs{display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap}
    .tab{padding:6px 14px;border-radius:6px;border:1px solid #30363d;background:#161b22;
         color:#8b949e;cursor:pointer;font-size:12px;font-weight:600}
    .tab.active{background:#1f6feb;border-color:#1f6feb;color:#fff}
    .tab:hover:not(.active){border-color:#58a6ff;color:#e6edf3}
    .summary{display:flex;gap:16px;margin-bottom:16px;flex-wrap:wrap}
    .stat{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:10px 16px}
    .stat-label{color:#8b949e;font-size:11px;text-transform:uppercase;letter-spacing:.5px}
    .stat-val{font-size:22px;font-weight:700;margin-top:4px}
    .green{color:#3fb950}.red{color:#f85149}.gold{color:#d29922}.gray{color:#8b949e}
    table{width:100%;border-collapse:collapse;background:#161b22;border-radius:8px;overflow:hidden}
    th{background:#21262d;color:#8b949e;font-size:11px;text-transform:uppercase;
       letter-spacing:.5px;padding:8px 10px;text-align:left;font-weight:600}
    td{padding:8px 10px;border-bottom:1px solid #21262d;vertical-align:middle}
    tr:last-child td{border-bottom:none}
    tr:hover td{background:#1c2128}
    .badge{display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;font-weight:700}
    .b-green{background:#1a4a2e;color:#3fb950;border:1px solid #238636}
    .b-red{background:#4a1a1a;color:#f85149;border:1px solid #da3633}
    .win{color:#3fb950;font-weight:700}.loss{color:#f85149;font-weight:700}
    .pending{color:#d29922;font-weight:600}
    .no-data{text-align:center;color:#8b949e;padding:40px}
  </style>
</head>
<body>
<nav>
  <span class="nav-brand">Polymarket Bot v2</span>
  <a href="/" class="nav-link">Dashboard</a>
  <a href="/news" class="nav-link">News Hub 🗞️</a>
  <a href="/intelligence" class="nav-link">Intelligence Hub 🧠</a>
  <a href="/btc5min" class="nav-link">BTC 5-Min ⚡</a>
  <a href="/markets" class="nav-link">Markets 🎯</a>
  <a href="/trades" class="nav-link active">Trades 📊</a>
  <a href="/history" class="nav-link">History 📅</a>
  <a href="/errors" class="nav-link">Error Log 🔴</a>
  <a href="/logs" class="nav-link">Decision Log 📋</a>
</nav>
<div class="container">
  <h2>Trades by Strategy</h2>

  <div class="tabs" id="strat-tabs">
    <div class="tab active" onclick="setStrat('ALL')">All</div>
    <div class="tab" onclick="setStrat('BTC5M-STRAT')">BTC 5-Min</div>
    <div class="tab" onclick="setStrat('BTC-STRAT')">BTC</div>
    <div class="tab" onclick="setStrat('ETH-STRAT')">ETH</div>
    <div class="tab" onclick="setStrat('SOL-STRAT')">SOL</div>
    <div class="tab" onclick="setStrat('XRP-STRAT')">XRP</div>
    <div class="tab" onclick="setStrat('MACRO-STRAT')">MACRO</div>
  </div>

  <div class="summary" id="summary"></div>

  <table>
    <thead>
      <tr>
        <th>Date</th><th>Time</th><th>Strategy</th><th>Market</th>
        <th>Side</th><th>Bet</th><th>Gap</th><th>P&L</th><th>Result</th>
      </tr>
    </thead>
    <tbody id="tbody"></tbody>
  </table>
</div>

<script>
let allTrades = [];
let currentStrat = 'ALL';

function setStrat(s) {
  currentStrat = s;
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  event.target.classList.add('active');
  render();
}

function render() {
  const rows = currentStrat === 'ALL' ? allTrades
    : allTrades.filter(t => t.tag === currentStrat);

  const wins    = rows.filter(t => t.win === true).length;
  const losses  = rows.filter(t => t.win === false).length;
  const pending = rows.filter(t => t.win === null || t.win === undefined).length;
  const totalPnl = rows.reduce((s,t) => s + (t.pnl || 0), 0);
  const totalBet = rows.reduce((s,t) => s + (t.bet || 0), 0);
  const wr = (wins + losses) > 0 ? (wins / (wins + losses) * 100).toFixed(0) : '—';

  // ── Risk-Reward Ratio (computado sobre los rows filtrados) ─────────────────
  const winPnls  = rows.filter(t => t.win === true  && (t.pnl || 0) > 0).map(t => t.pnl);
  const lossPnls = rows.filter(t => t.win === false && (t.pnl || 0) < 0).map(t => Math.abs(t.pnl));
  const avgWin   = winPnls.length  ? winPnls.reduce((s,v) => s+v, 0)  / winPnls.length  : 0;
  const avgLoss  = lossPnls.length ? lossPnls.reduce((s,v) => s+v, 0) / lossPnls.length : 0;
  const rrRaw    = avgLoss > 0 ? avgWin / avgLoss : null;
  const rrStr    = rrRaw !== null ? rrRaw.toFixed(2) + 'x' : '—';
  const rrColor  = rrRaw === null ? '' : rrRaw >= 1.5 ? 'green' : rrRaw >= 1.0 ? 'gold' : 'red';
  const rrTitle  = rrRaw !== null ? `avg_win $${avgWin.toFixed(2)} / avg_loss $${avgLoss.toFixed(2)}` : 'insufficient data';

  document.getElementById('summary').innerHTML = `
    <div class="stat"><div class="stat-label">Total Trades</div><div class="stat-val">${rows.length}</div></div>
    <div class="stat"><div class="stat-label">Win Rate</div><div class="stat-val ${parseFloat(wr)>=50?'green':'red'}">${wr}%</div></div>
    <div class="stat"><div class="stat-label">Wins / Losses</div><div class="stat-val"><span class="green">${wins}</span> / <span class="red">${losses}</span></div></div>
    <div class="stat"><div class="stat-label">Total P&L</div><div class="stat-val ${totalPnl>=0?'green':'red'}">${totalPnl>=0?'+$':'-$'}${Math.abs(totalPnl).toFixed(2)}</div></div>
    <div class="stat"><div class="stat-label">Total Bet</div><div class="stat-val gold">$${totalBet.toFixed(2)}</div></div>
    <div class="stat" title="${rrTitle}"><div class="stat-label">Avg R/R</div><div class="stat-val ${rrColor}" style="font-weight:700">${rrStr}</div></div>
    ${pending>0?`<div class="stat"><div class="stat-label">Pending</div><div class="stat-val gold">${pending}</div></div>`:''}
  `;

  const tbody = document.getElementById('tbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="9" class="no-data">No trades found</td></tr>';
    return;
  }

  tbody.innerHTML = [...rows].reverse().map(t => {
    const pnl    = t.pnl ?? null;
    const pnlStr = pnl !== null ? ((pnl >= 0 ? '+$' : '-$') + Math.abs(pnl).toFixed(2)) : '—';
    const pnlCls = pnl > 0 ? 'green' : pnl < 0 ? 'red' : 'gray';
    const res    = t.win === true ? '<span class="win">✓ WIN</span>'
                 : t.win === false ? '<span class="loss">✗ LOSS</span>'
                 : '<span class="pending">⏳ PENDING</span>';
    const sideCls = (t.side || t.order?.side) === 'YES' ? 'b-green' : 'b-red';
    const side    = t.side || t.order?.side || '—';
    const bet     = t.bet ?? t.order?.amount_usdc ?? 0;
    const gap     = t.gap != null ? (t.gap >= 0 ? '+' : '') + (t.gap * 100).toFixed(1) + '%' : '—';
    const tag     = t.tag || '—';
    const tagShort = tag.replace('-STRAT','');
    const market  = (t.market || t.order?.market_question || '—').substring(0, 45);
    const date    = t.date || (t.time ? t.time.substring(0,10) : '—');
    const time    = t.time ? (t.time.length > 10 ? t.time.substring(11,19) : t.time) : '—';
    return `<tr>
      <td class="gray">${date}</td>
      <td class="gray" style="white-space:nowrap">${time}</td>
      <td><span style="font-size:11px;font-weight:600;color:#58a6ff">${tagShort}</span></td>
      <td class="gray" style="font-size:11px;max-width:300px">${market}</td>
      <td><span class="badge ${sideCls}">${side}</span></td>
      <td>$${parseFloat(bet).toFixed(2)}</td>
      <td class="${parseFloat(gap)>=0?'green':'red'}">${gap}</td>
      <td class="${pnlCls}" style="font-weight:700">${pnlStr}</td>
      <td>${res}</td>
    </tr>`;
  }).join('');
}

async function load() {
  // Load resolved trades (with outcomes)
  const [resResp, tradesResp, posResp] = await Promise.all([
    fetch('/api/resolved_trades'),
    fetch('/api/trades'),
    fetch('/api/positions'),
  ]);
  const resData  = await resResp.json();
  const resolved = Array.isArray(resData) ? resData : (resData.trades || []);
  window._tradeSummary = Array.isArray(resData) ? null : (resData.summary || null);
  const placed   = await tradesResp.json();
  const open     = await posResp.json();

  // Build map of resolved by market+side+tag to avoid duplicates
  const resolvedKeys = new Set(resolved.map(r => `${r.tag}|${r.market}|${r.side}`));

  // Add pending (open positions not yet in resolved)
  const pending = open.map(p => ({
    date:   p.timestamp ? p.timestamp.substring(0,10) : '—',
    time:   p.timestamp ? p.timestamp.substring(11,19) : '—',
    tag:    p.tag || '—',
    market: p.market || '—',
    side:   p.side,
    bet:    p.usdc,
    gap:    null,
    pnl:    null,
    win:    null,
  }));

  // BTC5M resolved trades come from pnl_5min via status_5min
  let btc5mResolved = [];
  try {
    const s5 = await fetch('/api/status5min');
    const d5 = await s5.json();
    if (d5.recent_trades) {
      btc5mResolved = d5.recent_trades.map(t => ({
        date:   new Date().toISOString().substring(0,10),
        time:   t.time,
        tag:    'BTC5M-STRAT',
        market: t.market,
        side:   t.side,
        bet:    t.bet,
        gap:    t.gap,
        pnl:    t.pnl,
        win:    t.win,
        reason: t.reason || '',
      }));

    }
  } catch(e) {}

  allTrades = [...resolved, ...btc5mResolved, ...pending];
  // Deduplicate: prefer resolved over pending
  const seen = new Set();
  allTrades = allTrades.filter(t => {
    const k = `${t.tag}|${(t.market||'').substring(0,40)}|${t.side}|${t.time}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });

  render();
}

load();
setInterval(load, 10000);

// ── Session history ───────────────────────────────────────────────────────────
async function loadSessions() {
  const r = await fetch('/api/session_history');
  const sessions = await r.json();
  const el = document.getElementById('session-history');
  if (!sessions.length) { el.innerHTML = '<p class="no-data">No sessions yet.</p>'; return; }
  const rows = [...sessions].reverse().map(s => {
    const running = s.event === 'running';
    const pnl     = s.pnl ?? null;
    const pnlStr  = pnl !== null ? ((pnl >= 0 ? '+$' : '-$') + Math.abs(pnl).toFixed(2)) : '—';
    const pnlCls  = pnl > 0 ? 'green' : pnl < 0 ? 'red' : 'gray';
    const wr      = s.win_rate != null ? (s.win_rate * 100).toFixed(0) + '%' : '—';
    const start   = (s.ts_start || '').substring(11, 19) + ' ' + (s.ts_start || '').substring(0, 10);
    const end     = running ? '<span class="gold">RUNNING</span>' : (s.ts_end || '').substring(11, 19);
    return `<tr>
      <td class="gray" style="font-size:11px">${start}</td>
      <td class="gray" style="font-size:11px">${end}</td>
      <td>$${(s.bankroll_start ?? 0).toFixed(2)}</td>
      <td>${running ? '—' : '$' + (s.bankroll_end ?? 0).toFixed(2)}</td>
      <td class="${pnlCls}" style="font-weight:700">${pnlStr}</td>
      <td>${s.wins ?? '—'} / ${s.losses ?? '—'}</td>
      <td class="${parseFloat(wr) >= 50 ? 'green' : 'red'}">${wr}</td>
    </tr>`;
  }).join('');
  el.innerHTML = `
    <table>
      <thead><tr><th>Start</th><th>End</th><th>Bankroll In</th><th>Bankroll Out</th><th>P&L</th><th>W / L</th><th>WR</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}
loadSessions();

// ── Daily history ─────────────────────────────────────────────────────────────
async function loadHistory() {
  const r = await fetch('/api/daily_history');
  const days = await r.json();
  const el = document.getElementById('daily-history');
  if (!days.length) { el.innerHTML = '<p class="no-data">No history yet — first snapshot saves at UTC midnight.</p>'; return; }
  const rows = [...days].reverse().map(d => {
    const b5  = d.btc5m || {};
    const all = d.all_strats || {};
    const pnl = b5.pnl ?? 0;
    const cls = pnl >= 0 ? 'green' : 'red';
    const wr  = b5.win_rate ? (b5.win_rate * 100).toFixed(0) + '%' : '—';
    return `<tr>
      <td style="font-weight:600">${d.date}</td>
      <td class="${cls}" style="font-weight:700">${pnl >= 0 ? '+$' : '-$'}${Math.abs(pnl).toFixed(2)}</td>
      <td>${b5.wins ?? '—'} / ${b5.losses ?? '—'}</td>
      <td class="${parseFloat(wr) >= 50 ? 'green' : 'red'}">${wr}</td>
      <td>${b5.trades ?? '—'}</td>
      <td class="gray">$${d.bankroll_end?.toFixed(2) ?? '—'}</td>
    </tr>`;
  }).join('');
  el.innerHTML = `
    <table>
      <thead><tr><th>Date</th><th>BTC5M P&L</th><th>W / L</th><th>Win Rate</th><th>Trades</th><th>Bankroll EOD</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}
loadHistory();
</script>

<div class="container" style="margin-top:32px">
  <h2>Session History</h2>
  <div id="session-history"><p class="no-data">Loading...</p></div>
</div>

<div class="container" style="margin-top:24px">
  <h2>Daily History</h2>
  <div id="daily-history"><p class="no-data">Loading...</p></div>
</div>

</body>
</html>
"""


# ── Errors page ───────────────────────────────────────────────────────────────

@app.route("/errors")
def errors_page():
    return ERRORS_HTML

ERRORS_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Error Log — Polymarket Bot</title>
  <style>
    *{box-sizing:border-box;margin:0;padding:0}
    body{background:#0d1117;color:#e6edf3;font-family:'Segoe UI',system-ui,sans-serif;font-size:13px}
    nav{background:#161b22;border-bottom:1px solid #30363d;padding:10px 20px;display:flex;align-items:center;gap:20px}
    .nav-brand{font-weight:700;color:#3fb950;font-size:15px}
    .nav-link{color:#8b949e;text-decoration:none;font-size:13px;padding:4px 0}
    .nav-link:hover{color:#e6edf3}
    .nav-link.active{color:#e6edf3;border-bottom:2px solid #58a6ff}
    .container{padding:20px;max-width:1400px;margin:0 auto}
    h2{color:#e6edf3;font-size:16px;font-weight:600;margin-bottom:14px}
    .summary{display:flex;gap:16px;margin-bottom:20px;flex-wrap:wrap}
    .stat{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:12px 18px;min-width:130px}
    .stat-label{color:#8b949e;font-size:11px;text-transform:uppercase;letter-spacing:.5px}
    .stat-val{font-size:22px;font-weight:700;margin-top:4px}
    .red{color:#f85149}.green{color:#3fb950}.gray{color:#8b949e}.gold{color:#d29922}
    table{width:100%;border-collapse:collapse;background:#161b22;border-radius:8px;overflow:hidden}
    th{background:#21262d;color:#8b949e;font-size:11px;text-transform:uppercase;
       letter-spacing:.5px;padding:9px 12px;text-align:left;font-weight:600}
    td{padding:9px 12px;border-bottom:1px solid #21262d;vertical-align:top;font-size:12px}
    tr:last-child td{border-bottom:none}
    tr:hover td{background:#1c2128}
    .tag{display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;font-weight:700;
         background:#2c0d0d;color:#f85149;border:1px solid #da3633}
    .ctx{color:#8b949e;font-size:11px}
    .no-data{text-align:center;color:#8b949e;padding:40px}
    .upd{color:#8b949e;font-size:11px;text-align:right;margin-top:8px}
    .filter-bar{display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap;align-items:center}
    .btn{padding:5px 12px;border-radius:6px;border:1px solid #30363d;background:#161b22;
         color:#8b949e;cursor:pointer;font-size:12px;font-weight:600}
    .btn.active{background:#da3633;border-color:#da3633;color:#fff}
    .btn:hover:not(.active){border-color:#f85149;color:#e6edf3}
    input[type=text]{background:#161b22;border:1px solid #30363d;color:#e6edf3;padding:5px 10px;
                     border-radius:6px;font-size:12px;width:220px}
    input[type=text]:focus{outline:none;border-color:#58a6ff}
  </style>
</head>
<body>
<nav>
  <span class="nav-brand">Polymarket Bot v2</span>
  <a href="/" class="nav-link">Dashboard</a>
  <a href="/news" class="nav-link">News Hub 🗞️</a>
  <a href="/intelligence" class="nav-link">Intelligence Hub 🧠</a>
  <a href="/btc5min" class="nav-link">BTC 5-Min ⚡</a>
  <a href="/markets" class="nav-link">Markets 🎯</a>
  <a href="/trades" class="nav-link">Trades 📊</a>
  <a href="/history" class="nav-link">History 📅</a>
  <a href="/errors" class="nav-link active">Error Log 🔴</a>
  <a href="/logs" class="nav-link">Decision Log 📋</a>
</nav>

<div class="container">
  <h2>Error Log</h2>

  <div class="summary" id="summary"></div>

  <div class="filter-bar">
    <button class="btn active" onclick="setTag('ALL')">All</button>
    <button class="btn" onclick="setTag('BTC5M-STRAT')">BTC5M</button>
    <button class="btn" onclick="setTag('BTC-STRAT')">BTC</button>
    <button class="btn" onclick="setTag('MACRO-STRAT')">Macro</button>
    <button class="btn" onclick="setTag('POSITION-MGR')">Position Mgr</button>
    <input type="text" id="search" placeholder="Search errors..." oninput="render()">
    <button class="btn" onclick="clearLog()" style="margin-left:auto;color:#f85149;border-color:#da3633">Clear file</button>
  </div>

  <div id="table-wrap"><p class="no-data">Loading...</p></div>
  <p class="upd" id="upd-ts"></p>
</div>

<script>
let allErrors = [];
let currentTag = 'ALL';

function setTag(t) {
  currentTag = t;
  document.querySelectorAll('.filter-bar .btn').forEach(b => b.classList.toggle('active', b.textContent.trim() === t || (t==='ALL' && b.textContent==='All')));
  render();
}

function render() {
  const q = document.getElementById('search').value.toLowerCase();
  let rows = [...allErrors].reverse();
  if (currentTag !== 'ALL') rows = rows.filter(e => e.tag === currentTag);
  if (q) rows = rows.filter(e => (e.error+e.tag+e.context).toLowerCase().includes(q));

  if (!rows.length) {
    document.getElementById('table-wrap').innerHTML = '<p class="no-data">No errors match filter.</p>';
    return;
  }
  document.getElementById('table-wrap').innerHTML = `
    <table>
      <thead><tr><th>Time</th><th>Tag</th><th>Error</th><th>Context</th></tr></thead>
      <tbody>${rows.map(e => `<tr>
        <td class="gray" style="white-space:nowrap">${e.ts?.substring(0,10)} ${e.time}</td>
        <td><span class="tag">${e.tag}</span></td>
        <td style="color:#f85149;max-width:600px;word-break:break-word">${e.error}</td>
        <td class="ctx">${e.context || '—'}</td>
      </tr>`).join('')}</tbody>
    </table>`;
}

async function load() {
  const r = await fetch('/api/errors');
  allErrors = await r.json();

  const byTag = {};
  allErrors.forEach(e => { byTag[e.tag] = (byTag[e.tag]||0) + 1; });
  const topTag = Object.entries(byTag).sort((a,b)=>b[1]-a[1])[0];

  document.getElementById('summary').innerHTML = `
    <div class="stat"><div class="stat-label">Total Errors</div><div class="stat-val red">${allErrors.length}</div></div>
    <div class="stat"><div class="stat-label">Unique Tags</div><div class="stat-val">${Object.keys(byTag).length}</div></div>
    <div class="stat"><div class="stat-label">Most Errors</div><div class="stat-val gold">${topTag ? topTag[0].replace('-STRAT','') : '—'}</div></div>
    <div class="stat"><div class="stat-label">Last Error</div><div class="stat-val" style="font-size:14px">${allErrors.length ? allErrors[allErrors.length-1].time : '—'}</div></div>
  `;
  render();
  document.getElementById('upd-ts').textContent = 'Updated ' + new Date().toLocaleTimeString();
}

async function clearLog() {
  if (!confirm('Delete all errors from logs/errors.jsonl?')) return;
  await fetch('/api/errors/clear', {method:'POST'});
  allErrors = [];
  document.getElementById('summary').innerHTML = '';
  document.getElementById('table-wrap').innerHTML = '<p class="no-data">Log cleared.</p>';
}

load();
setInterval(load, 15000);
</script>
</body>
</html>
"""


# ── History page ──────────────────────────────────────────────────────────────

@app.route("/api/verify_trades")
def api_verify_trades():
    """
    Verify recorded trades against Polymarket CLOB oracle.
    For each trade with condition_id: check actual winner vs recorded win.
    """
    date_str = request.args.get("date", "").strip()
    path = os.path.join("logs", "resolved_trades.jsonl")
    results = []
    try:
        trades = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    t = json.loads(line)
                    if date_str and t.get("date") != date_str:
                        continue
                    trades.append(t)
                except Exception:
                    pass

        import requests as _req
        for t in trades:
            cid = t.get("condition_id", "")
            result = {
                "time":         t.get("time", ""),
                "date":         t.get("date", ""),
                "market":       t.get("market", ""),
                "side":         t.get("side", ""),
                "win":          t.get("win"),
                "pnl":          t.get("pnl", 0),
                "condition_id": cid,
                "status":       "unverifiable",
                "actual_winner": None,
                "match":        None,
            }
            if not cid:
                results.append(result)
                continue
            try:
                r = _req.get(f"https://clob.polymarket.com/markets/{cid}", timeout=5)
                data = r.json()
                tokens = data.get("tokens") or []
                if not tokens:
                    result["status"] = "no_token_data"
                    results.append(result)
                    continue
                up_wins = tokens[0].get("winner", False)
                dn_wins = tokens[1].get("winner", False) if len(tokens) > 1 else False
                if not up_wins and not dn_wins:
                    result["status"] = "pending"
                    results.append(result)
                    continue
                actual_winner = "YES" if up_wins else "NO"
                result["actual_winner"] = actual_winner
                recorded_win = t.get("win")
                side = t.get("side", "")
                expected_win = (actual_winner == side)
                result["match"]  = (expected_win == recorded_win)
                result["status"] = "verified" if result["match"] else "MISMATCH"
            except Exception as e:
                result["status"] = "error"
            results.append(result)
    except Exception as e:
        return jsonify({"error": str(e)})

    total       = len(results)
    verified    = sum(1 for r in results if r["status"] == "verified")
    mismatches  = sum(1 for r in results if r["status"] == "MISMATCH")
    unverif     = sum(1 for r in results if r["status"] == "unverifiable")
    return jsonify({
        "total": total, "verified": verified,
        "mismatches": mismatches, "unverifiable": unverif,
        "trades": results,
    })


@app.route("/api/trades_by_date")
def api_trades_by_date():
    date_str = request.args.get("date", "").strip()
    if not date_str:
        return jsonify([])
    path = os.path.join("logs", "resolved_trades.jsonl")
    try:
        trades = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    t = json.loads(line)
                    if t.get("date") == date_str:
                        trades.append(t)
                except Exception:
                    pass
        return jsonify(trades)
    except Exception:
        return jsonify([])


@app.route("/history")
def history_page():
    return HISTORY_HTML

HISTORY_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>History — Polymarket Bot</title>
  <style>
    *{box-sizing:border-box;margin:0;padding:0}
    body{background:#0d1117;color:#e6edf3;font-family:'Segoe UI',system-ui,sans-serif;font-size:13px}
    nav{background:#161b22;border-bottom:1px solid #30363d;padding:10px 20px;display:flex;align-items:center;gap:20px}
    .nav-brand{font-weight:700;color:#3fb950;font-size:15px}
    .nav-link{color:#8b949e;text-decoration:none;font-size:13px;padding:4px 0}
    .nav-link:hover{color:#e6edf3}
    .nav-link.active{color:#e6edf3;border-bottom:2px solid #58a6ff}
    .container{padding:20px;max-width:1400px;margin:0 auto}
    h2{color:#e6edf3;font-size:16px;font-weight:600;margin-bottom:14px;margin-top:28px}
    h2:first-child{margin-top:0}
    .summary{display:flex;gap:16px;margin-bottom:20px;flex-wrap:wrap}
    .stat{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:12px 18px;min-width:130px}
    .stat-label{color:#8b949e;font-size:11px;text-transform:uppercase;letter-spacing:.5px}
    .stat-val{font-size:22px;font-weight:700;margin-top:4px}
    .green{color:#3fb950}.red{color:#f85149}.gold{color:#d29922}.gray{color:#8b949e}
    table{width:100%;border-collapse:collapse;background:#161b22;border-radius:8px;overflow:hidden;margin-bottom:8px}
    th{background:#21262d;color:#8b949e;font-size:11px;text-transform:uppercase;
       letter-spacing:.5px;padding:9px 12px;text-align:left;font-weight:600}
    td{padding:9px 12px;border-bottom:1px solid #21262d;vertical-align:middle}
    tr:last-child td{border-bottom:none}
    tr:hover td{background:#1c2128}
    .bar-wrap{background:#21262d;border-radius:4px;height:8px;width:120px;overflow:hidden;display:inline-block;vertical-align:middle;margin-left:8px}
    .bar-fill{height:100%;border-radius:4px;transition:width .3s}
    .badge{display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;font-weight:700}
    .b-green{background:#1a4a2e;color:#3fb950;border:1px solid #238636}
    .b-red{background:#4a1a1a;color:#f85149;border:1px solid #da3633}
    .b-gray{background:#21262d;color:#8b949e;border:1px solid #30363d}
    .no-data{text-align:center;color:#8b949e;padding:40px}
    tr.day-row{cursor:pointer}
    tr.day-row:hover td{background:#1a2233}
    tr.day-row.selected td{background:#0d1a2e;border-left:3px solid #58a6ff}
    .divider{border:none;border-top:1px solid #21262d;margin:28px 0}
    .upd{color:#8b949e;font-size:11px;text-align:right;margin-top:8px}
  </style>
</head>
<body>
<nav>
  <span class="nav-brand">Polymarket Bot v2</span>
  <a href="/" class="nav-link">Dashboard</a>
  <a href="/news" class="nav-link">News Hub 🗞️</a>
  <a href="/intelligence" class="nav-link">Intelligence Hub 🧠</a>
  <a href="/btc5min" class="nav-link">BTC 5-Min ⚡</a>
  <a href="/markets" class="nav-link">Markets 🎯</a>
  <a href="/trades" class="nav-link">Trades 📊</a>
  <a href="/history" class="nav-link active">History 📅</a>
  <a href="/errors" class="nav-link">Error Log 🔴</a>
  <a href="/logs" class="nav-link">Decision Log 📋</a>
</nav>

<div class="container">

  <!-- ── Daily overview ── -->
  <h2>Daily P&L Overview</h2>
  <div class="summary" id="daily-summary"></div>
  <div id="daily-table"><p class="no-data">Loading...</p></div>

  <!-- ── Day drill-down ── -->
  <div id="day-detail" style="display:none;margin-top:20px">
    <div style="display:flex;align-items:center;gap:14px;margin-bottom:12px">
      <h2 id="day-detail-title" style="margin:0">Trades for —</h2>
      <button id="btn-verify" onclick="verifyDay()"
        style="background:#21262d;color:#e6edf3;border:1px solid #30363d;border-radius:6px;
               padding:5px 14px;font-size:12px;cursor:pointer">
        🔍 Verify on-chain
      </button>
      <span id="verify-result" style="font-size:12px;color:#8b949e"></span>
    </div>
    <div id="day-trades-table"><p class="no-data">Loading...</p></div>
  </div>

  <hr class="divider">

  <!-- ── Session log ── -->
  <h2>Session Log</h2>
  <div id="session-table"><p class="no-data">Loading...</p></div>

  <p class="upd" id="upd-ts"></p>
</div>

<script>
async function load() {
  const [dr, sr, stR] = await Promise.all([
    fetch('/api/daily_history').then(r=>r.json()),
    fetch('/api/session_history').then(r=>r.json()),
    fetch('/api/status5min').then(r=>r.json()).catch(()=>null),
  ]);

  // ── Daily ──────────────────────────────────────────────────────────────────
  const days = [...dr].reverse();
  const totalPnl   = days.reduce((s,d) => s + (d.btc5m?.pnl ?? 0), 0);
  const totalTrades= days.reduce((s,d) => s + (d.btc5m?.trades ?? 0), 0);
  const totalWins  = days.reduce((s,d) => s + (d.btc5m?.wins ?? 0), 0);
  const totalLoss  = days.reduce((s,d) => s + (d.btc5m?.losses ?? 0), 0);
  const overallWR  = (totalWins + totalLoss) > 0 ? totalWins / (totalWins + totalLoss) : null;
  const bestDay    = days.reduce((m,d) => (d.btc5m?.pnl ?? 0) > (m?.btc5m?.pnl ?? -Infinity) ? d : m, null);
  const worstDay   = days.reduce((m,d) => (d.btc5m?.pnl ?? 0) < (m?.btc5m?.pnl ?? Infinity) ? d : m, null);

  const pnlCls = v => v >= 0 ? 'green' : 'red';
  const fmt    = v => (v >= 0 ? '+$' : '-$') + Math.abs(v).toFixed(2);

  const bestPnl  = bestDay?.btc5m?.pnl ?? 0;
  const worstPnl = worstDay?.btc5m?.pnl ?? 0;
  document.getElementById('daily-summary').innerHTML = `
    <div class="stat"><div class="stat-label">Total P&L</div><div class="stat-val ${pnlCls(totalPnl)}">${fmt(totalPnl)}</div></div>
    <div class="stat"><div class="stat-label">Days Tracked</div><div class="stat-val">${days.length}</div></div>
    <div class="stat"><div class="stat-label">Overall WR</div><div class="stat-val ${overallWR == null ? 'gray' : overallWR >= .5 ? 'green' : 'red'}">${overallWR != null ? (overallWR*100).toFixed(0)+'%' : '—'}</div></div>
    <div class="stat"><div class="stat-label">Total Trades</div><div class="stat-val">${totalTrades}</div></div>
    <div class="stat"><div class="stat-label">Best Day</div><div class="stat-val ${bestPnl > 0 ? 'green' : bestPnl < 0 ? 'red' : 'gray'}">${bestDay ? fmt(bestPnl) : '—'}</div></div>
    <div class="stat"><div class="stat-label">Worst Day</div><div class="stat-val ${worstPnl < 0 ? 'red' : worstPnl > 0 ? 'green' : 'gray'}">${worstDay ? fmt(worstPnl) : '—'}</div></div>
  `;

  let selectedDate = null;

  async function verifyDay() {
    if (!selectedDate) return;
    const btn = document.getElementById('btn-verify');
    const res = document.getElementById('verify-result');
    btn.disabled = true;
    btn.textContent = '⏳ Verifying...';
    res.textContent = '';
    try {
      const r = await fetch('/api/verify_trades?date=' + encodeURIComponent(selectedDate));
      const d = await r.json();
      if (d.error) { res.textContent = 'Error: ' + d.error; return; }
      const { total, verified, mismatches, unverifiable } = d;
      const pending = total - verified - mismatches - unverifiable;
      if (mismatches > 0) {
        res.style.color = '#f85149';
        res.textContent = `⚠️ ${mismatches} MISMATCH${mismatches>1?'ES':''} found out of ${total} trades`;
      } else if (verified > 0) {
        res.style.color = '#3fb950';
        res.textContent = `✓ ${verified} verified OK | ${unverifiable} unverifiable (no condition_id) | ${pending} pending`;
      } else {
        res.style.color = '#8b949e';
        res.textContent = `${unverifiable} unverifiable (old trades lack condition_id) | ${pending} pending`;
      }
      // Overlay verification badges on trades table rows
      if (d.trades) {
        d.trades.forEach((t, i) => {
          const rows = document.querySelectorAll('#day-trades-table tbody tr');
          if (rows[i]) {
            const badge = t.status === 'verified'  ? '<span style="color:#3fb950;font-size:11px">✓</span>'
                        : t.status === 'MISMATCH'  ? '<span style="color:#f85149;font-size:11px">✗ MISMATCH</span>'
                        : t.status === 'pending'   ? '<span style="color:#d29922;font-size:11px">⏳</span>'
                        : '<span style="color:#555;font-size:11px">?</span>';
            const lastTd = rows[i].querySelector('td:last-child');
            if (lastTd) lastTd.innerHTML += ' ' + badge;
          }
        });
      }
    } catch(e) {
      res.style.color = '#f85149';
      res.textContent = 'Request failed';
    } finally {
      btn.disabled = false;
      btn.textContent = '🔍 Verify on-chain';
    }
  }

  async function loadDayDetail(date) {
    selectedDate = date;
    document.getElementById('day-detail').style.display = 'block';
    document.getElementById('day-detail-title').textContent = 'Trades for ' + date;
    document.getElementById('day-trades-table').innerHTML = '<p class="no-data">Loading...</p>';

    // Highlight selected row
    document.querySelectorAll('tr.day-row').forEach(r => r.classList.remove('selected'));
    const sel = document.querySelector(`tr.day-row[data-date="${date}"]`);
    if (sel) sel.classList.add('selected');

    try {
      const r = await fetch('/api/trades_by_date?date=' + encodeURIComponent(date));
      const trades = await r.json();
      if (!trades.length) {
        document.getElementById('day-trades-table').innerHTML = '<p class="no-data">No trades found for this day.</p>';
        return;
      }
      trades.sort((a,b) => (a.time||'').localeCompare(b.time||''));
      const wins   = trades.filter(t => t.win === true).length;
      const losses = trades.filter(t => t.win === false).length;
      const pnlSum = trades.reduce((s,t) => s + (t.pnl||0), 0);
      const wr     = (wins+losses) > 0 ? (wins/(wins+losses)*100).toFixed(0)+'%' : '—';
      const rows = trades.map(t => {
        const p = t.pnl ?? 0;
        const g = t.gap ?? 0;
        const winBadge = t.win === true
          ? '<span class="badge b-green">WIN</span>'
          : t.win === false
          ? '<span class="badge b-red">LOSS</span>'
          : '<span class="badge b-gray">OPEN</span>';
        return `<tr>
          <td class="gray">${t.time||'—'}</td>
          <td style="max-width:280px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${t.market||'—'}</td>
          <td>${t.side||'—'}</td>
          <td style="color:${Math.abs(g)>=0.25?'#3fb950':Math.abs(g)>=0.15?'#d29922':'#8b949e'}">${(g*100).toFixed(1)}%</td>
          <td>${winBadge}</td>
          <td class="${p>=0?'green':'red'}" style="font-weight:700">${p>=0?'+$':'-$'}${Math.abs(p).toFixed(2)}</td>
          <td class="gray">${t.tag||'—'}</td>
        </tr>`;
      }).join('');
      document.getElementById('day-trades-table').innerHTML = `
        <div style="display:flex;gap:16px;margin-bottom:12px;flex-wrap:wrap">
          <div class="stat"><div class="stat-label">Trades</div><div class="stat-val">${trades.length}</div></div>
          <div class="stat"><div class="stat-label">W / L</div><div class="stat-val"><span class="green">${wins}</span> / <span class="red">${losses}</span></div></div>
          <div class="stat"><div class="stat-label">Win Rate</div><div class="stat-val ${wins/(wins+losses||1)>=.5?'green':'red'}">${wr}</div></div>
          <div class="stat"><div class="stat-label">P&L</div><div class="stat-val ${pnlSum>=0?'green':'red'}">${pnlSum>=0?'+$':'-$'}${Math.abs(pnlSum).toFixed(2)}</div></div>
        </div>
        <table>
          <thead><tr><th>Time</th><th>Market</th><th>Side</th><th>Gap</th><th>Result</th><th>P&L</th><th>Strategy</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>`;
    } catch(e) {
      document.getElementById('day-trades-table').innerHTML = '<p class="no-data">Error loading trades.</p>';
    }
  }

  const dayRow = d => {
    const b5  = d.btc5m || {};
    const pnl = b5.pnl ?? 0;
    const wr  = (b5.wins + b5.losses) > 0 ? b5.wins / (b5.wins + b5.losses) : null;
    const wrPct = wr != null ? (wr * 100).toFixed(0) : null;
    const wrBar = wr != null ? `<span class="bar-wrap"><span class="bar-fill" style="width:${(wr*100).toFixed(0)}%;background:${wr>=.5?'#3fb950':'#f85149'}"></span></span>` : '';
    const live  = d._live ? `<span style="font-size:10px;color:#3fb950;margin-left:6px">● LIVE</span>` : '';
    return `<tr class="day-row" data-date="${d.date}" onclick="loadDayDetail('${d.date}')"${d._live ? ' style="background:#0d1a10"' : ''}>
      <td style="font-weight:600">${d.date}${live}</td>
      <td class="${pnlCls(pnl)}" style="font-weight:700">${fmt(pnl)}</td>
      <td>${b5.wins ?? 0} / ${b5.losses ?? 0}</td>
      <td>${wrPct != null ? `<span class="${wr>=.5?'green':'red'}">${wrPct}%</span>${wrBar}` : '—'}</td>
      <td class="gray">${b5.trades ?? 0}</td>
      <td class="gray">${d.bankroll_end != null ? '$'+d.bankroll_end.toFixed(2) : d._live ? '<span class="green">live</span>' : '—'}</td>
    </tr>`;
  };

  // Build live today row from status.json (ET date: UTC-4 in May)
  let todayRow = null;
  if (stR && stR.pnl_summary) {
    const ps = stR.pnl_summary;
    const etNow = new Date(Date.now() - 4*3600*1000);
    const todayDate = etNow.toISOString().substring(0,10);
    const alreadyHaveToday = days.some(d => d.date === todayDate);
    if (!alreadyHaveToday) {
      todayRow = { date: todayDate, _live: true, btc5m: {
        pnl: ps.total_pnl ?? 0, wins: ps.wins ?? 0, losses: ps.losses ?? 0,
        trades: ps.resolved ?? 0, win_rate: ps.win_rate ?? 0
      }};
    }
  }

  const allDays = todayRow ? [todayRow, ...days] : days;
  if (!allDays.length) {
    document.getElementById('daily-table').innerHTML = '<p class="no-data">No data yet.</p>';
  } else {
    document.getElementById('daily-table').innerHTML = `
      <table>
        <thead><tr><th>Date</th><th>BTC5M P&L</th><th>W / L</th><th>Win Rate</th><th>Trades</th><th>Bankroll EOD</th></tr></thead>
        <tbody>${allDays.map(dayRow).join('')}</tbody>
      </table>`;
  }

  // ── Sessions ──────────────────────────────────────────────────────────────
  const sessions = [...sr].reverse().filter(s => s.event !== 'running' || s.pnl != null);
  const running  = sr.find(s => s.event === 'running');

  const fmtTs = ts => {
    if (!ts) return '—';
    const d = new Date(ts);
    return d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
  };
  const dur = (s, e) => {
    if (!s || !e) return '—';
    const ms = new Date(e) - new Date(s);
    const m = Math.floor(ms / 60000);
    return m < 60 ? m + 'm' : (m/60).toFixed(1) + 'h';
  };

  let sRows = sessions.filter(s=>s.event==='end').map(s => {
    const pnl = s.pnl ?? 0;
    const wr  = s.win_rate != null ? (s.win_rate * 100).toFixed(0) + '%' : '—';
    const wrCls = s.win_rate == null ? 'gray' : s.win_rate >= .5 ? 'green' : 'red';
    return `<tr>
      <td class="gray">${fmtTs(s.ts_start)}</td>
      <td class="gray">${fmtTs(s.ts_end)}</td>
      <td class="gray">${dur(s.ts_start, s.ts_end)}</td>
      <td>$${s.bankroll_start?.toFixed(2) ?? '—'} → $${s.bankroll_end?.toFixed(2) ?? '—'}</td>
      <td class="${pnlCls(pnl)}" style="font-weight:700">${fmt(pnl)}</td>
      <td>${s.wins ?? 0}W / ${s.losses ?? 0}L</td>
      <td class="${wrCls}">${wr}</td>
    </tr>`;
  }).join('');

  if (running) {
    sRows = `<tr>
      <td class="gray">${fmtTs(running.ts_start)}</td>
      <td colspan="2"><span class="badge b-green">● RUNNING</span></td>
      <td>$${running.bankroll_start?.toFixed(2) ?? '—'} → live</td>
      <td class="gray">—</td><td class="gray">—</td><td class="gray">—</td>
    </tr>` + sRows;
  }

  document.getElementById('session-table').innerHTML = sRows ? `
    <table>
      <thead><tr><th>Start</th><th>End</th><th>Duration</th><th>Bankroll</th><th>P&L</th><th>W/L</th><th>WR</th></tr></thead>
      <tbody>${sRows}</tbody>
    </table>` : '<p class="no-data">No sessions recorded yet.</p>';

  document.getElementById('upd-ts').textContent = 'Updated ' + new Date().toLocaleTimeString();
}

load();
setInterval(load, 30000);
</script>
</body>
</html>
"""


# ── Market Selections config ──────────────────────────────────────────────────

MARKET_SELECTIONS_FILE = os.path.join("logs", "market_selections.json")

_DEFAULT_SELECTIONS = {
    "macro_enabled_types": ["fed", "cpi", "unemployment", "gdp"],
    "sports_watched": [],
}

def _load_market_selections() -> dict:
    try:
        with open(MARKET_SELECTIONS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in _DEFAULT_SELECTIONS.items():
            data.setdefault(k, v)
        return data
    except Exception:
        return dict(_DEFAULT_SELECTIONS)

def _save_market_selections(data: dict):
    os.makedirs("logs", exist_ok=True)
    tmp = MARKET_SELECTIONS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, MARKET_SELECTIONS_FILE)


# ── Markets page HTML ─────────────────────────────────────────────────────────

MARKETS_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Markets — Polymarket Bot</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: #0d1117; color: #e6edf3; font-family: 'Segoe UI', system-ui, sans-serif; font-size: 15px; padding: 20px; line-height: 1.4; }
    .header { display: flex; align-items: center; gap: 14px; padding: 16px 22px; background: #161b22; border: 1px solid #30363d; border-radius: 10px; margin-bottom: 16px; }
    .header-title { font-size: 22px; font-weight: 700; }
    .header-nav { margin-left: 20px; display: flex; gap: 15px; flex-wrap: wrap; }
    .nav-link { color: #58a6ff; text-decoration: none; font-size: 14px; font-weight: 600; }
    .nav-link:hover { text-decoration: underline; }
    .card { background: #161b22; border: 1px solid #30363d; border-radius: 10px; padding: 20px; margin-bottom: 16px; }
    .card-title { font-size: 11px; font-weight: 700; color: #c9d1d9; text-transform: uppercase; letter-spacing: 1.2px; margin-bottom: 14px; }

    /* Tabs */
    .tabs { display: flex; gap: 0; margin-bottom: 16px; border-bottom: 2px solid #30363d; }
    .tab-btn {
      padding: 10px 28px; font-size: 15px; font-weight: 600; cursor: pointer;
      background: none; border: none; color: #8b949e;
      border-bottom: 3px solid transparent; margin-bottom: -2px; transition: color .15s;
    }
    .tab-btn.active { color: #e6edf3; border-bottom-color: #58a6ff; }
    .tab-btn:hover:not(.active) { color: #c9d1d9; }
    .tab-pane { display: none; }
    .tab-pane.active { display: block; }

    /* Type toggles */
    .type-toggles { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 18px; }
    .type-btn {
      padding: 8px 20px; border-radius: 20px; border: 1.5px solid #30363d;
      background: #21262d; color: #8b949e; font-size: 14px; font-weight: 600;
      cursor: pointer; transition: all .15s;
    }
    .type-btn.on { background: #0d2c3a; color: #58a6ff; border-color: #1a3a50; }
    .type-btn.on:hover { background: #102f40; }
    .type-btn:hover:not(.on) { border-color: #58a6ff; color: #c9d1d9; }

    /* Market list */
    .market-list { display: flex; flex-direction: column; gap: 8px; }
    .market-item {
      display: flex; align-items: center; gap: 14px;
      padding: 12px 16px; background: #0d1117; border: 1px solid #21262d;
      border-radius: 8px; transition: border-color .15s;
    }
    .market-item:hover { border-color: #30363d; }
    .market-item.watched { border-color: #238636; background: #0d1f0d; }
    .market-q { flex: 1; font-size: 14px; }
    .market-meta { display: flex; gap: 14px; align-items: center; font-size: 13px; color: #8b949e; white-space: nowrap; }
    .prob-badge { font-weight: 700; font-size: 14px; }
    .prob-yes { color: #3fb950; }
    .prob-no  { color: #f85149; }
    .watch-btn {
      padding: 5px 14px; border-radius: 6px; border: 1px solid #238636;
      background: #0d2c0d; color: #3fb950; font-size: 13px; font-weight: 600;
      cursor: pointer; transition: all .15s; white-space: nowrap;
    }
    .watch-btn:hover { background: #133a13; }
    .watch-btn.watching { background: #2c0d0d; border-color: #f85149; color: #f85149; }
    .watch-btn.watching:hover { background: #3a1313; }

    /* Watched list */
    .watched-section { margin-bottom: 20px; }
    .watched-item {
      display: flex; align-items: center; gap: 12px; padding: 10px 14px;
      background: #0d2c0d; border: 1px solid #238636; border-radius: 8px; margin-bottom: 6px;
    }
    .watched-item .wq { flex: 1; font-size: 14px; color: #3fb950; }
    .remove-btn {
      padding: 4px 12px; border-radius: 6px; border: 1px solid #4a1c1c;
      background: #2c0d0d; color: #f85149; font-size: 12px; font-weight: 600;
      cursor: pointer; transition: background .15s;
    }
    .remove-btn:hover { background: #3a1313; }

    /* Spinner / status */
    .loading { text-align: center; padding: 40px; color: #8b949e; font-size: 14px; }
    .save-notice { font-size: 13px; color: #3fb950; margin-left: 12px; opacity: 0; transition: opacity .3s; }
    .save-notice.show { opacity: 1; }
    .type-labels { display: grid; grid-template-columns: repeat(4,1fr); gap: 10px; margin-bottom: 16px; }
    .type-desc { background: #0d1117; border: 1px solid #21262d; border-radius: 8px; padding: 12px; font-size: 13px; }
    .type-desc .t-name { font-weight: 700; color: #58a6ff; margin-bottom: 4px; }
    .type-desc .t-desc { color: #8b949e; }
    table { width: 100%; border-collapse: collapse; font-size: 14px; }
    th { text-align: left; padding: 9px 12px; color: #c9d1d9; border-bottom: 1px solid #21262d; font-size: 12px; text-transform: uppercase; letter-spacing: .5px; }
    td { padding: 9px 12px; border-bottom: 1px solid #1c2128; vertical-align: middle; }
    tr:hover td { background: #1c2128; }
  </style>
</head>
<body>

<div class="header">
  <div class="header-title">Polymarket Bot</div>
  <div class="header-nav">
    <a href="/" class="nav-link">Dashboard</a>
    <a href="/news" class="nav-link">News Hub 🗞️</a>
    <a href="/intelligence" class="nav-link">Intelligence Hub 🧠</a>
    <a href="/btc5min" class="nav-link">BTC 5-Min ⚡</a>
    <a href="/markets" class="nav-link" style="color:#e6edf3; border-bottom:2px solid #58a6ff;">Markets 🎯</a>
    <a href="/trades" class="nav-link">Trades 📊</a>
    <a href="/history" class="nav-link">History 📅</a>
    <a href="/errors" class="nav-link">Error Log 🔴</a>
    <a href="/logs" class="nav-link">Decision Log 📋</a>
  </div>
</div>

<!-- Tabs -->
<div class="tabs">
  <button class="tab-btn active" onclick="switchTab('macro')">Macro &amp; Politics</button>
  <button class="tab-btn" onclick="switchTab('sports')">Sports</button>
</div>

<!-- ── MACRO TAB ───────────────────────────────────────────────────────────── -->
<div class="tab-pane active" id="tab-macro">

  <div class="card">
    <div class="card-title">Event Types — Strategy will trade news matching enabled types</div>

    <div class="type-labels">
      <div class="type-desc">
        <div class="t-name">FED</div>
        <div class="t-desc">Federal Reserve / FOMC rate decisions</div>
      </div>
      <div class="type-desc">
        <div class="t-name">CPI</div>
        <div class="t-desc">Consumer Price Index / inflation reports</div>
      </div>
      <div class="type-desc">
        <div class="t-name">UNEMPLOYMENT</div>
        <div class="t-desc">Jobless claims / nonfarm payrolls</div>
      </div>
      <div class="type-desc">
        <div class="t-name">GDP</div>
        <div class="t-desc">Economic growth / recession data</div>
      </div>
    </div>

    <div class="type-toggles" id="macro-type-toggles">
      <button class="type-btn" id="type-fed"          onclick="toggleType('fed')">FED</button>
      <button class="type-btn" id="type-cpi"          onclick="toggleType('cpi')">CPI</button>
      <button class="type-btn" id="type-unemployment" onclick="toggleType('unemployment')">UNEMPLOYMENT</button>
      <button class="type-btn" id="type-gdp"          onclick="toggleType('gdp')">GDP</button>
    </div>
    <span id="macro-save-notice" class="save-notice">✓ Saved</span>
  </div>

  <div class="card">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;">
      <div class="card-title" style="margin:0">Live Polymarket Markets — Macro &amp; Politics</div>
      <div style="display:flex;gap:8px;align-items:center;">
        <input id="macro-search" placeholder="Filter markets..." style="background:#0d1117;border:1px solid #30363d;color:#e6edf3;padding:6px 12px;border-radius:6px;font-size:13px;width:200px">
        <button onclick="loadMacroMarkets()" style="background:#21262d;border:1px solid #30363d;color:#e6edf3;padding:6px 14px;border-radius:6px;cursor:pointer;font-size:13px;">↺ Refresh</button>
      </div>
    </div>
    <div id="macro-market-list" class="loading">Loading markets from Polymarket...</div>
  </div>
</div>

<!-- ── SPORTS TAB ──────────────────────────────────────────────────────────── -->
<div class="tab-pane" id="tab-sports">

  <div class="card watched-section" id="watched-sports-card">
    <div class="card-title">Currently Watching <span id="watched-count" style="color:#3fb950"></span></div>
    <div id="watched-sports-list"><span style="color:#8b949e;font-size:13px">No matches being watched. Select from the list below.</span></div>
  </div>

  <div class="card">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;">
      <div class="card-title" style="margin:0">Live Polymarket Sports Markets</div>
      <div style="display:flex;gap:8px;align-items:center;">
        <input id="sports-search" placeholder="Filter by team..." style="background:#0d1117;border:1px solid #30363d;color:#e6edf3;padding:6px 12px;border-radius:6px;font-size:13px;width:200px">
        <button onclick="loadSportsMarkets()" style="background:#21262d;border:1px solid #30363d;color:#e6edf3;padding:6px 14px;border-radius:6px;cursor:pointer;font-size:13px;">↺ Refresh</button>
      </div>
    </div>
    <div id="sports-market-list" class="loading">Loading sports markets from Polymarket...</div>
  </div>
</div>

<script>
  // ── Tab switching ────────────────────────────────────────────────────────────
  function switchTab(tab) {
    document.querySelectorAll('.tab-btn').forEach((b,i) => b.classList.toggle('active', ['macro','sports'][i] === tab));
    document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
    document.getElementById('tab-' + tab).classList.add('active');
  }

  // ── Selections state ─────────────────────────────────────────────────────────
  let enabledTypes   = new Set();
  let watchedSports  = [];   // [{home_team, away_team, kickoff_utc, market_question, condition_id}]
  let macroMarkets   = [];
  let sportsMarkets  = [];

  async function loadSelections() {
    const r = await fetch('/api/markets/selections');
    const d = await r.json();
    enabledTypes  = new Set(d.macro_enabled_types || []);
    watchedSports = d.sports_watched || [];
    renderTypeToggles();
    renderWatchedSports();
  }

  // ── Macro type toggles ───────────────────────────────────────────────────────
  function renderTypeToggles() {
    ['fed','cpi','unemployment','gdp'].forEach(t => {
      const btn = document.getElementById('type-' + t);
      if (btn) btn.classList.toggle('on', enabledTypes.has(t));
    });
  }

  async function toggleType(t) {
    if (enabledTypes.has(t)) enabledTypes.delete(t);
    else enabledTypes.add(t);
    renderTypeToggles();
    await fetch('/api/markets/macro/types', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({types: [...enabledTypes]}),
    });
    const notice = document.getElementById('macro-save-notice');
    notice.classList.add('show');
    setTimeout(() => notice.classList.remove('show'), 2000);
  }

  // ── Macro market list ────────────────────────────────────────────────────────
  async function loadMacroMarkets() {
    document.getElementById('macro-market-list').innerHTML = '<div class="loading">Fetching from Polymarket...</div>';
    const r = await fetch('/api/markets/macro');
    macroMarkets = await r.json();
    renderMacroMarkets();
  }

  function renderMacroMarkets() {
    const q = (document.getElementById('macro-search').value || '').toLowerCase();
    const filtered = macroMarkets.filter(m => !q || m.question.toLowerCase().includes(q));
    const el = document.getElementById('macro-market-list');
    if (!filtered.length) { el.innerHTML = '<div class="loading">No markets found.</div>'; return; }
    el.innerHTML = filtered.map(m => {
      const yp  = (m.yes_prob * 100).toFixed(0);
      const pc  = m.yes_prob >= 0.5 ? 'prob-yes' : 'prob-no';
      const vol = m.volume >= 1000 ? '$' + (m.volume/1000).toFixed(0) + 'k' : '$' + m.volume.toFixed(0);
      const end = m.end_date ? new Date(m.end_date).toLocaleDateString() : '—';
      const typeTag = m.macro_type ? `<span style="background:#0d1f2c;color:#79c0ff;padding:2px 8px;border-radius:4px;font-size:11px;font-weight:700">${m.macro_type.toUpperCase()}</span>` : '';
      return `<div class="market-item">
        <div class="market-q">${typeTag} ${m.question}</div>
        <div class="market-meta">
          <span class="prob-badge ${pc}">YES ${yp}%</span>
          <span>${vol}</span>
          <span>exp ${end}</span>
        </div>
      </div>`;
    }).join('');
  }

  document.addEventListener('DOMContentLoaded', () => {
    const si = document.getElementById('macro-search');
    if (si) si.addEventListener('input', renderMacroMarkets);
    const ss = document.getElementById('sports-search');
    if (ss) ss.addEventListener('input', renderSportsMarkets);
  });

  // ── Sports watched list ──────────────────────────────────────────────────────
  function renderWatchedSports() {
    const el = document.getElementById('watched-sports-list');
    const cnt = document.getElementById('watched-count');
    cnt.textContent = watchedSports.length ? `(${watchedSports.length})` : '';
    if (!watchedSports.length) {
      el.innerHTML = '<span style="color:#8b949e;font-size:13px">No matches being watched. Select from the list below.</span>';
      return;
    }
    el.innerHTML = watchedSports.map((w, i) => `
      <div class="watched-item">
        <div class="wq">${w.home_team} vs ${w.away_team}</div>
        <div style="font-size:12px;color:#8b949e">${(w.market_question || '').substring(0,50)}</div>
        <button class="remove-btn" onclick="removeSports(${i})">Remove</button>
      </div>
    `).join('');
    renderSportsMarkets();  // re-render to update Watch buttons
  }

  async function removeSports(idx) {
    watchedSports.splice(idx, 1);
    await fetch('/api/markets/sports/watch', {
      method: 'DELETE',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({index: idx}),
    });
    renderWatchedSports();
  }

  // ── Sports market list ───────────────────────────────────────────────────────
  async function loadSportsMarkets() {
    document.getElementById('sports-market-list').innerHTML = '<div class="loading">Fetching from Polymarket...</div>';
    const r = await fetch('/api/markets/sports');
    sportsMarkets = await r.json();
    renderSportsMarkets();
  }

  function isWatched(condId) {
    return watchedSports.some(w => w.condition_id === condId);
  }

  function renderSportsMarkets() {
    const q = (document.getElementById('sports-search').value || '').toLowerCase();
    const filtered = sportsMarkets.filter(m => !q || m.question.toLowerCase().includes(q));
    const el = document.getElementById('sports-market-list');
    if (!filtered.length) { el.innerHTML = '<div class="loading">No sports markets found.</div>'; return; }
    el.innerHTML = filtered.map(m => {
      const yp  = (m.yes_prob * 100).toFixed(0);
      const pc  = m.yes_prob >= 0.5 ? 'prob-yes' : 'prob-no';
      const vol = m.volume >= 1000 ? '$' + (m.volume/1000).toFixed(0) + 'k' : '$' + m.volume.toFixed(0);
      const end = m.end_date ? new Date(m.end_date).toLocaleDateString() : '—';
      const watching = isWatched(m.condition_id);
      const btnClass = watching ? 'watch-btn watching' : 'watch-btn';
      const btnText  = watching ? '✓ Watching' : 'Watch';
      const btnClick = watching ? '' : `onclick="watchSports('${m.condition_id}','${m.question.replace(/'/g,"\\'")}','${m.end_date || ''}','${(m.home_team||'').replace(/'/g,"\\'")}','${(m.away_team||'').replace(/'/g,"\\'")}')"`;
      return `<div class="market-item${watching ? ' watched' : ''}">
        <div class="market-q">${m.question}</div>
        <div class="market-meta">
          <span class="prob-badge ${pc}">YES ${yp}%</span>
          <span>${vol}</span>
          <span>exp ${end}</span>
        </div>
        <button class="${btnClass}" ${btnClick}>${btnText}</button>
      </div>`;
    }).join('');
  }

  async function watchSports(condId, question, endDate, homeTeam, awayTeam) {
    const entry = {
      condition_id:   condId,
      market_question: question,
      kickoff_utc:    endDate,
      home_team:      homeTeam || 'Team A',
      away_team:      awayTeam || 'Team B',
    };
    watchedSports.push(entry);
    await fetch('/api/markets/sports/watch', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(entry),
    });
    renderWatchedSports();
    renderSportsMarkets();
  }

  // ── Init ─────────────────────────────────────────────────────────────────────
  loadSelections();
  loadMacroMarkets();
  loadSportsMarkets();
</script>
</body>
</html>"""


# ── Markets routes ────────────────────────────────────────────────────────────

@app.route("/markets")
def page_markets():
    return render_template_string(MARKETS_HTML)


@app.route("/api/markets/selections")
def api_markets_selections():
    return jsonify(_load_market_selections())


@app.route("/api/markets/macro/types", methods=["POST"])
def api_markets_macro_types():
    data = request.get_json(force=True)
    sel  = _load_market_selections()
    sel["macro_enabled_types"] = list(data.get("types", []))
    _save_market_selections(sel)
    return jsonify({"ok": True, "macro_enabled_types": sel["macro_enabled_types"]})


@app.route("/api/markets/macro")
def api_markets_macro():
    """Fetch active macro/politics markets from Polymarket, classify by type."""
    import requests as _req
    _MACRO_SEARCHES = {
        "fed":          ["federal reserve", "fed rate", "rate cut", "rate hike", "fomc", "interest rate"],
        "cpi":          ["cpi", "inflation", "consumer price"],
        "unemployment": ["unemployment", "jobless", "nonfarm"],
        "gdp":          ["gdp", "recession", "economic growth"],
        "politics":     ["election", "president", "congress", "senate", "legislation", "vote",
                         "war", "geopolitical", "tariff", "sanctions"],
    }
    _ALL_KW = [kw for kws in _MACRO_SEARCHES.values() for kw in kws]
    results = []
    seen    = set()
    try:
        for offset in range(0, 600, 100):
            r = _req.get("https://gamma-api.polymarket.com/markets",
                         params={"active": "true", "closed": "false",
                                 "limit": 100, "offset": offset,
                                 "order": "volume", "ascending": "false"},
                         timeout=10)
            batch = r.json()
            if not batch:
                break
            for m in batch:
                q   = (m.get("question") or "").lower()
                cid = m.get("conditionId") or m.get("id", "")
                if cid in seen:
                    continue
                if not any(kw in q for kw in _ALL_KW):
                    continue
                seen.add(cid)
                macro_type = next((t for t, kws in _MACRO_SEARCHES.items() if any(k in q for k in kws)), None)
                try:
                    p_raw  = m.get("outcomePrices", "[0.5,0.5]")
                    p_list = json.loads(p_raw) if isinstance(p_raw, str) else p_raw
                    yp     = float(p_list[0])
                except Exception:
                    yp = 0.5
                if not (0.03 < yp < 0.97):
                    continue
                results.append({
                    "question":    m.get("question", ""),
                    "condition_id": cid,
                    "yes_prob":    round(yp, 4),
                    "volume":      float(m.get("volume") or 0),
                    "end_date":    m.get("endDate", ""),
                    "macro_type":  macro_type,
                })
        results.sort(key=lambda x: x["volume"], reverse=True)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(results)


@app.route("/api/markets/sports")
def api_markets_sports():
    """Fetch active sports win markets from Polymarket."""
    import requests as _req
    _WIN_KW     = ("win", "beat", "defeat", "advance", "champion", "title", "qualify")
    _EXCLUDE_KW = ("bitcoin", "btc", "eth", "crypto", "election", "fed", "cpi",
                   "nfl draft", "nba draft", "top scorer", "mvp")
    import re as _re

    def _extract_teams(question):
        q = question.strip()
        m = _re.search(r'Will (.+?) (?:beat|defeat|win(?:\s+against)?)\s+(.+?)[\?$]', q, _re.IGNORECASE)
        if m:
            return m.group(1).strip(), m.group(2).strip().rstrip("?").strip()
        m = _re.search(r'(.+?)\s+(?:vs\.?|versus)\s+(.+?)[\?$]', q, _re.IGNORECASE)
        if m:
            t1 = _re.sub(r'(?i)^will\s+', '', m.group(1)).strip()
            return t1, m.group(2).strip().rstrip("?").strip()
        return None, None

    results = []
    seen    = set()
    try:
        for offset in range(0, 500, 100):
            r = _req.get("https://gamma-api.polymarket.com/markets",
                         params={"active": "true", "closed": "false",
                                 "limit": 100, "offset": offset,
                                 "order": "volume", "ascending": "false"},
                         timeout=10)
            batch = r.json()
            if not batch:
                break
            for m in batch:
                q   = (m.get("question") or "").lower()
                cid = m.get("conditionId") or m.get("id", "")
                if cid in seen:
                    continue
                if any(ex in q for ex in _EXCLUDE_KW):
                    continue
                if not any(kw in q for kw in _WIN_KW):
                    continue
                seen.add(cid)
                try:
                    p_raw  = m.get("outcomePrices", "[0.5,0.5]")
                    p_list = json.loads(p_raw) if isinstance(p_raw, str) else p_raw
                    yp     = float(p_list[0])
                except Exception:
                    yp = 0.5
                if not (0.03 < yp < 0.97):
                    continue
                raw_q   = m.get("question", "")
                home, away = _extract_teams(raw_q)
                results.append({
                    "question":    raw_q,
                    "condition_id": cid,
                    "yes_prob":    round(yp, 4),
                    "volume":      float(m.get("volume") or 0),
                    "end_date":    m.get("endDate", ""),
                    "home_team":   home or "",
                    "away_team":   away or "",
                })
        results.sort(key=lambda x: x["volume"], reverse=True)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(results)


@app.route("/api/markets/sports/watch", methods=["POST", "DELETE"])
def api_markets_sports_watch():
    sel = _load_market_selections()
    if request.method == "POST":
        entry = request.get_json(force=True)
        # Avoid duplicates by condition_id
        existing_ids = {w.get("condition_id") for w in sel["sports_watched"]}
        if entry.get("condition_id") not in existing_ids:
            sel["sports_watched"].append(entry)
    else:  # DELETE
        data = request.get_json(force=True)
        idx  = data.get("index", -1)
        if 0 <= idx < len(sel["sports_watched"]):
            sel["sports_watched"].pop(idx)
    _save_market_selections(sel)
    return jsonify({"ok": True, "sports_watched": sel["sports_watched"]})


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 50)
    print("  Polymarket Bot Dashboard v2")
    print("  http://localhost:5000")
    print("  Ctrl+C to stop")
    print("=" * 50)
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)

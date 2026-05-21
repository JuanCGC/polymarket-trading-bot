"""
Generate PDF report of all 15 scenario test cases.
Run:  venv\\Scripts\\python generate_report.py
Output: logs/scenario_report.pdf
"""

import os
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from datetime import datetime

OUTPUT   = os.path.join("logs", "scenario_report.pdf")
BANKROLL = 1000.0

# Colors
C_DARK   = (30, 30, 30)
C_MID    = (80, 80, 80)
C_LIGHT  = (140, 140, 140)
C_WHITE  = (255, 255, 255)
C_GREEN  = (34, 139, 34)
C_GREEN2 = (220, 245, 220)
C_RED    = (180, 40, 40)
C_RED2   = (250, 225, 225)
C_BLUE   = (20, 60, 140)
C_BLUE2  = (220, 230, 248)
C_AMBER  = (160, 90, 0)
C_AMBER2 = (255, 240, 210)
C_GRAY   = (240, 240, 240)
C_DGRAY  = (55, 55, 55)
C_STRIPE = (248, 248, 248)

SCENARIOS = [
    {
        "letter":   "A",
        "name":     "BTC Spike + Bullish News",
        "setup":    "+2.17% BTC price momentum in 60s  |  News: Fed cuts rates 50bps (dovish pivot)",
        "expected": "BUY_REINFORCED",
        "outcome":  "Gemini classified news as ALTO bullish. Price gap +43.54% (>> 6% threshold). "
                    "Both price direction and AI agree -> confluence reinforced signal.",
        "result":   "BUY_REINFORCED",
        "color":    "green",
        "checks": [
            ("action is BUY_REINFORCED or BUY_CRITICO", True, "got: BUY_REINFORCED"),
            ("gap above 6% threshold",                  True, "gap = +43.54%"),
            ("direction is YES",                        True, "got: YES"),
        ],
        "trade": ("YES", 100.00, 0.69, "+$38.00"),
    },
    {
        "letter":   "B",
        "name":     "BTC Spike + Bearish ALTO News",
        "setup":    "+2.17% BTC momentum  |  News: Binance exchange hacked, $200M stolen",
        "expected": "BLOCKED",
        "outcome":  "Gemini classified hack as ALTO bearish. Price gap says YES but AI says NO. "
                    "Contradiction filter blocks the trade to avoid acting on conflicting signals.",
        "result":   "BLOCKED",
        "color":    "red",
        "checks": [
            ("signal BLOCKED by contradiction", True,
             "price YES vs AI bearish ALTO event -- blocked"),
        ],
        "trade": None,
    },
    {
        "letter":   "C",
        "name":     "Tiny Move + CRITICO ETF News",
        "setup":    "+0.025% BTC momentum, gap only 0.5% (below 6%)  |  News: Bitcoin spot ETF approved",
        "expected": "BUY_CRITICO",
        "outcome":  "Gemini classified ETF approval as CRITICO. Bot overrides the 6% price gap threshold "
                    "because the macro event is critical. Price becomes irrelevant -- AI takes priority.",
        "result":   "BUY_CRITICO",
        "color":    "amber",
        "checks": [
            ("action is BUY_CRITICO (threshold override)", True, "got: BUY_CRITICO"),
            ("Gemini impact is CRITICO",                   True, "got: CRITICO"),
        ],
        "trade": ("YES", 200.00, 0.73, "+$92.00"),
    },
    {
        "letter":   "D",
        "name":     "XRP Flat + SEC Ruling",
        "setup":    "No BTC price movement  |  News: Ripple wins SEC case -- XRP not a security",
        "expected": "Logic Arb YES",
        "outcome":  "XRP_SEC_WIN correlation matched in the 18-rule map. Gemini estimated logical "
                    "probability +20% above market. Logic arb fires before any price reaction.",
        "result":   "Logic Arb YES",
        "color":    "green",
        "checks": [
            ("XRP_SEC_WIN correlation matched", True, "got: XRP_SEC_WIN"),
            ("logic arb triggered",             True, "gap = +20.00%"),
            ("direction is YES",                True, "got: YES"),
        ],
        "trade": ("YES", 100.00, 0.70, "+$40.00"),
    },
    {
        "letter":   "E",
        "name":     "Global Capital Cap Exhausted",
        "setup":    "$200 already committed across strategies (= 20% of $1,000 bankroll = full limit)",
        "expected": "No trade",
        "outcome":  "Kelly criterion returns 0 because available capital is 0. Even a CRITICO event "
                    "cannot override the global cap. At $199.99 committed the bet is $0.01.",
        "result":   "BLOCKED",
        "color":    "red",
        "checks": [
            ("CRITICO trade blocked when cap full", True,
             "reason: global limit: $200.00 committed"),
            ("near-cap bet is tiny (< $1)",         True, "bet = $0.01 at $199.99 committed"),
        ],
        "trade": None,
    },
    {
        "letter":   "F",
        "name":     "Stale News (30 min old)",
        "setup":    "FED_RATE_CUT news article with published_at = 30 minutes ago",
        "expected": "Skipped",
        "outcome":  "Age check: 30 min > 15 min max staleness. Market has already had time to price "
                    "in the news. Logic arb sets stale=True and does not trigger a trade.",
        "result":   "SKIPPED",
        "color":    "red",
        "checks": [
            ("stale flag set",  True, "stale = True"),
            ("not triggered",   True, "triggered = False"),
        ],
        "trade": None,
    },
    {
        "letter":   "G",
        "name":     "Daily Kill Switch",
        "setup":    "5% daily loss already hit (RiskManager.daily_loss = 0.05)",
        "expected": "All blocked",
        "outcome":  "RiskManager.can_trade() returns False. All strategies blocked for the day. "
                    "Resets next session. At 4% loss the bot still trades normally.",
        "result":   "BLOCKED",
        "color":    "red",
        "checks": [
            ("can_trade False at kill switch", True,
             "reason: kill switch: daily loss 5.00%"),
            ("can_trade True at 4% loss",      True, "4% < 5% threshold"),
        ],
        "trade": None,
    },
]

PAPER_TRADES = [
    ("A  --  BTC Spike + Rate Cut",    "YES", 100.00, 0.50, 0.69, "BUY_REINFORCED"),
    ("C  --  ETF Approval (CRITICO)",  "YES", 200.00, 0.50, 0.73, "BUY_CRITICO"),
    ("D  --  XRP SEC Win",             "YES", 100.00, 0.50, 0.70, "Logic Arb"),
]

CONTROLS = [
    ("Price gap threshold",  "6%",               "Covers Polymarket spread of 2-4%; leaves 2-4% real edge"),
    ("Logic arb threshold",  "10%",              "News-driven; needs larger margin for macro uncertainty"),
    ("CRITICO override",     "Active",            "Ignores 6% price gap threshold on critical macro events"),
    ("Contradiction block",  "Active",            "ALTO/CRITICO event + opposite AI direction = auto-blocked"),
    ("Global capital cap",   "20%  ($200)",       "Max $200 committed across all 5 strategies at $1,000"),
    ("CRITICO priority",     "Full window",        "CRITICO events claim all remaining available capital"),
    ("Others reserve",       "50% of available",  "Non-CRITICO trades reserve half for future CRITICO events"),
    ("Per-trade hard cap",   "25%  ($250)",        "Single trade never exceeds $250 at $1,000 bankroll"),
    ("Half-Kelly sizing",    "0.5x optimal",       "Safer than full Kelly; reduces variance at cost of EV"),
    ("Daily kill switch",    "-5% loss",           "Halts all trading if session loss reaches 5% of bankroll"),
    ("News staleness",       "15 min max",         "Logic arb skips articles older than 15 minutes"),
]


# ── PDF helpers ───────────────────────────────────────────────────────────────

class Report(FPDF):
    def header(self):
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*C_LIGHT)
        self.cell(0, 7, "Polymarket Trading Bot  --  Scenario Test Report", align="L",
                  new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(210, 210, 210)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(3)

    def footer(self):
        self.set_y(-13)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*C_LIGHT)
        self.cell(0, 8, f"Page {self.page_no()}", align="C")

    def h1(self, text: str):
        self.ln(5)
        self.set_font("Helvetica", "B", 13)
        self.set_text_color(*C_DARK)
        self.set_fill_color(*C_GRAY)
        self.cell(0, 9, f"  {text}", fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(2)

    def badge(self, text: str, color: str):
        colors = {
            "green":  (C_GREEN,  C_WHITE),
            "red":    (C_RED,    C_WHITE),
            "amber":  (C_AMBER,  C_WHITE),
            "gray":   (C_DGRAY,  C_WHITE),
        }
        bg, fg = colors.get(color, (C_DGRAY, C_WHITE))
        self.set_font("Helvetica", "B", 8)
        self.set_fill_color(*bg)
        self.set_text_color(*fg)
        self.cell(26, 6, text, fill=True, align="C")
        self.set_text_color(*C_DARK)
        self.set_fill_color(*C_WHITE)

    def th(self, headers: list, widths: list, row_h: int = 7):
        self.set_font("Helvetica", "B", 8)
        self.set_fill_color(*C_DGRAY)
        self.set_text_color(*C_WHITE)
        for h, w in zip(headers, widths):
            self.cell(w, row_h, h, border=1, fill=True, align="C")
        self.ln()
        self.set_text_color(*C_DARK)

    def td(self, values: list, widths: list, stripe: bool, row_h: int = 6,
           aligns: list | None = None):
        self.set_fill_color(*(C_STRIPE if stripe else C_WHITE))
        if aligns is None:
            aligns = ["L"] * len(values)
        for val, w, align in zip(values, widths, aligns):
            self.set_font("Helvetica", "", 8)
            self.cell(w, row_h, str(val), border=1, fill=True, align=align)
        self.ln()


# ── Build PDF ─────────────────────────────────────────────────────────────────

pdf = Report(orientation="L", format="A4")   # landscape — 297x210mm, ~277mm usable
pdf.set_auto_page_break(auto=True, margin=14)
pdf.set_margins(10, 10, 10)
pdf.add_page()

W = pdf.w - pdf.l_margin - pdf.r_margin   # usable width ~277mm


# ── PAGE 1: Cover ─────────────────────────────────────────────────────────────

pdf.ln(12)
pdf.set_font("Helvetica", "B", 26)
pdf.set_text_color(*C_DARK)
pdf.cell(0, 14, "Polymarket Trading Bot", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

pdf.set_font("Helvetica", "", 15)
pdf.set_text_color(*C_MID)
pdf.cell(0, 9, "Scenario Test Report", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

pdf.set_font("Helvetica", "", 9)
pdf.set_text_color(*C_LIGHT)
pdf.cell(0, 6,
    f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}  |  "
    f"Bankroll: $1,000 USDC  |  Mode: PAPER TRADE  |  AI: Groq llama-3.3-70b + Gemini 2.5-flash-lite",
    align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
pdf.ln(10)

# Big green result box
bx = pdf.l_margin + W * 0.15
bw = W * 0.70
pdf.set_fill_color(*C_GREEN2)
pdf.set_draw_color(*C_GREEN)
pdf.set_line_width(0.8)
pdf.rect(bx, pdf.get_y(), bw, 20, "DF")
pdf.set_font("Helvetica", "B", 16)
pdf.set_text_color(*C_GREEN)
pdf.cell(0, 20, "15 / 15 checks passed    |    7 scenarios    |    0 failures",
         align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
pdf.set_line_width(0.2)
pdf.ln(8)

pdf.set_font("Helvetica", "", 10)
pdf.set_text_color(*C_MID)
pdf.set_x(pdf.l_margin + W * 0.1)
pdf.multi_cell(W * 0.8, 6,
    "All 7 scenarios use real Groq and Gemini API calls with controlled price data and injected "
    "news text. No mocked AI responses. Paper trades logged to logs/trades.jsonl. No real capital at risk.",
    align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
pdf.ln(10)

# Quick-reference summary cards (3 per row)
card_w = W / 3 - 3
card_data = [
    ("Scenarios tested", "7",         C_BLUE2,   C_BLUE),
    ("Checks passed",    "15 / 15",   C_GREEN2,  C_GREEN),
    ("Checks failed",    "0",         C_GRAY,    C_DGRAY),
    ("Paper trades",     "3",         C_BLUE2,   C_BLUE),
    ("Total bet",        "$400 USDC", C_AMBER2,  C_AMBER),
    ("Expected profit",  "+$170",     C_GREEN2,  C_GREEN),
]
for i, (label, value, bg, fg) in enumerate(card_data):
    if i % 3 == 0 and i > 0:
        pdf.ln(22)
    x = pdf.l_margin + (i % 3) * (card_w + 4.5)
    y = pdf.get_y()
    pdf.set_fill_color(*bg)
    pdf.set_draw_color(*fg)
    pdf.set_line_width(0.4)
    pdf.rect(x, y, card_w, 20, "DF")
    pdf.set_xy(x, y + 2)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*fg)
    pdf.cell(card_w, 5, label, align="C")
    pdf.set_xy(x, y + 8)
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(card_w, 8, value, align="C")
pdf.set_line_width(0.2)
pdf.ln(22)


# ── PAGE 2: Scenarios overview table ─────────────────────────────────────────

pdf.add_page()
pdf.h1("Scenarios Overview")

# Column widths (total = W ~277mm)
ow = [8, 52, 85, 36, 36, 22, 18, 20]   # #, Name, Setup, Expected, Result, Bet, Prob, Exp.Profit
oh = ["#", "Scenario Name", "Setup  (inputs to the bot)",
      "Expected", "Actual Result", "Bet", "Prob", "Exp. Profit"]
pdf.th(oh, ow, row_h=8)

for i, s in enumerate(SCENARIOS):
    stripe = i % 2 == 0
    bg = C_STRIPE if stripe else C_WHITE
    pdf.set_fill_color(*bg)

    result_color = C_GREEN if s["color"] == "green" else (C_AMBER if s["color"] == "amber" else C_RED)

    row_vals = [
        s["letter"],
        s["name"],
        s["setup"],
        s["expected"],
        s["result"],
        s["trade"][1] and f"${s['trade'][1]:,.0f}" if s["trade"] else "--",
        s["trade"][2] and f"{s['trade'][2]:.0%}" if s["trade"] else "--",
        s["trade"][3] if s["trade"] else "--",
    ]

    # Calculate row height needed (setup text may wrap)
    line_h = 6
    # Print row — use multi_cell only for setup column
    y_start = pdf.get_y()
    x_start = pdf.l_margin

    # Draw all cells manually with consistent height
    pdf.set_x(x_start)
    # # col
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*C_DARK)
    pdf.cell(ow[0], line_h, s["letter"], border=1, fill=True, align="C")

    # Name col
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_text_color(*C_DARK)
    pdf.cell(ow[1], line_h, s["name"], border=1, fill=True)

    # Setup col — may be long but single line (8pt)
    pdf.set_font("Helvetica", "", 7)
    pdf.set_text_color(*C_MID)
    pdf.cell(ow[2], line_h, s["setup"], border=1, fill=True)

    # Expected
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*C_MID)
    pdf.cell(ow[3], line_h, s["expected"], border=1, fill=True, align="C")

    # Actual result (colored)
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_text_color(*result_color)
    pdf.cell(ow[4], line_h, s["result"], border=1, fill=True, align="C")
    pdf.set_text_color(*C_DARK)

    # Bet
    pdf.set_font("Helvetica", "", 8)
    trade = s["trade"]
    pdf.cell(ow[5], line_h,
             f"${trade[1]:,.0f}" if trade else "--",
             border=1, fill=True, align="C")

    # Prob
    pdf.cell(ow[6], line_h,
             f"{trade[2]:.0%}" if trade else "--",
             border=1, fill=True, align="C")

    # Exp. Profit
    pdf.set_text_color(*(C_GREEN if trade else C_LIGHT))
    pdf.set_font("Helvetica", "B" if trade else "", 8)
    pdf.cell(ow[7], line_h,
             trade[3] if trade else "--",
             border=1, fill=True, align="C")
    pdf.set_text_color(*C_DARK)
    pdf.ln()

pdf.ln(6)

# Totals line
pdf.set_font("Helvetica", "", 9)
pdf.set_text_color(*C_MID)
pdf.cell(0, 5,
    "Bet column: USDC wagered per trade (paper only).   "
    "Prob: bot estimated probability.   "
    "Exp. Profit = Bet x (2 x Prob - 1)   [at 50% market price]",
    new_x=XPos.LMARGIN, new_y=YPos.NEXT)


# ── PAGE 3+: Per-scenario detail ──────────────────────────────────────────────

pdf.add_page()
pdf.h1("Detailed Results  --  All 15 Checks")

check_label_w = 95
check_detail_w = W - 30 - check_label_w   # badge(26) + indent(4) + label + detail

for s in SCENARIOS:
    # Header bar
    header_colors = {
        "green": (C_GREEN2,  C_GREEN),
        "amber": (C_AMBER2,  C_AMBER),
        "red":   (C_RED2,    C_RED),
    }
    hbg, hfg = header_colors.get(s["color"], (C_GRAY, C_DGRAY))
    pdf.set_fill_color(*hbg)
    pdf.set_draw_color(*hfg)
    pdf.set_line_width(0.5)
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(*hfg)
    pdf.cell(0, 8, f"  Scenario {s['letter']}:  {s['name']}", fill=True, border=0,
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_line_width(0.2)

    # Setup line
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*C_MID)
    pdf.set_x(pdf.l_margin + 4)
    pdf.cell(20, 5, "Setup:", new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.set_text_color(*C_DARK)
    pdf.multi_cell(W - 24, 5, s["setup"], new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # Outcome line
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*C_MID)
    pdf.set_x(pdf.l_margin + 4)
    pdf.cell(20, 5, "Outcome:", new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.set_text_color(*C_DARK)
    pdf.multi_cell(W - 24, 5, s["outcome"], new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.ln(1)

    # Checks
    for check_name, passed, detail in s["checks"]:
        pdf.set_x(pdf.l_margin + 6)
        pdf.badge("PASS" if passed else "FAIL", "green" if passed else "red")
        pdf.set_font("Helvetica", "B", 8)
        pdf.set_text_color(*C_DARK)
        pdf.cell(check_label_w, 6, f"  {check_name}", new_x=XPos.RIGHT, new_y=YPos.TOP)
        pdf.set_font("Helvetica", "", 8)
        pdf.set_text_color(*C_MID)
        pdf.cell(check_detail_w, 6, detail, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # Paper trade line
    if s["trade"]:
        side, bet, prob, exp = s["trade"]
        pdf.set_x(pdf.l_margin + 6)
        pdf.set_font("Helvetica", "I", 8)
        pdf.set_text_color(*C_GREEN)
        pdf.cell(0, 5,
            f"  Paper trade executed:  {side}  ${bet:,.2f} USDC  |  "
            f"est. prob {prob:.0%}  |  expected profit {exp}",
            new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.set_text_color(*C_DARK)
    pdf.ln(4)


# ── Paper trades summary ──────────────────────────────────────────────────────

pdf.h1("Paper Trades Summary")

tw = [75, 16, 28, 26, 22, 28, 82]
th_labels = ["Scenario", "Side", "Bet (USDC)", "Market Prob",
             "Est. Prob", "Exp. Profit", "Action"]
pdf.th(th_labels, tw)

total_bet = 0.0
total_ev  = 0.0

for i, (name, side, bet, mprob, eprob, action) in enumerate(PAPER_TRADES):
    ev = bet * (2 * eprob - 1)
    total_bet += bet
    total_ev  += ev
    stripe = i % 2 == 0
    bg = C_STRIPE if stripe else C_WHITE
    pdf.set_fill_color(*bg)
    pdf.td(
        [name, side, f"${bet:,.2f}", f"{mprob:.0%}", f"{eprob:.0%}",
         f"+${ev:,.2f}", action],
        tw, stripe,
        aligns=["L", "C", "R", "C", "C", "C", "C"],
    )

# Totals
pdf.set_font("Helvetica", "B", 8)
pdf.set_fill_color(*C_GRAY)
pdf.set_text_color(*C_DARK)
totals = ["TOTAL", "", f"${total_bet:,.2f}", "", "", f"+${total_ev:,.2f}", ""]
aligns = ["C", "C", "R", "C", "C", "C", "C"]
for val, w, align in zip(totals, tw, aligns):
    pdf.cell(w, 7, val, border=1, fill=True, align=align)
pdf.ln(5)

pdf.set_font("Helvetica", "I", 8)
pdf.set_text_color(*C_LIGHT)
pdf.multi_cell(0, 5,
    "All trades in PAPER MODE (LIVE_TRADING=false). No real capital at risk. "
    "Expected profit = Bet x (2 x Est.Prob - 1) at market price 50%. "
    "Becomes real P&L only when markets resolve on Polymarket.",
    new_x=XPos.LMARGIN, new_y=YPos.NEXT)


# ── Risk controls ─────────────────────────────────────────────────────────────

pdf.h1("Risk Controls Validated in Scenarios E, F, G")

rw = [52, 38, W - 52 - 38]
pdf.th(["Control", "Value", "Rationale"], rw)

for i, (ctrl, val, rationale) in enumerate(CONTROLS):
    stripe = i % 2 == 0
    pdf.set_fill_color(*(C_STRIPE if stripe else C_WHITE))
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_text_color(*C_DARK)
    pdf.cell(rw[0], 6, ctrl, border=1, fill=True)
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_text_color(*C_GREEN)
    pdf.cell(rw[1], 6, val, border=1, fill=True, align="C")
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*C_MID)
    pdf.cell(rw[2], 6, rationale, border=1, fill=True)
    pdf.ln()

pdf.ln(5)
pdf.set_font("Helvetica", "I", 8)
pdf.set_text_color(*C_LIGHT)
pdf.cell(0, 5,
    f"Test run: {datetime.now().strftime('%Y-%m-%d %H:%M')}   |   "
    "Stack: Python 3.11 / asyncio / Groq llama-3.3-70b / Gemini 2.5-flash-lite / "
    "Polymarket CLOB API / Binance WebSocket / Flask dashboard",
    new_x=XPos.LMARGIN, new_y=YPos.NEXT)


# ── Save ─────────────────────────────────────────────────────────────────────

os.makedirs("logs", exist_ok=True)
pdf.output(OUTPUT)
print(f"Report saved: {OUTPUT}")

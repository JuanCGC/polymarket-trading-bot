import csv, io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

raw = """marketName,action,usdcAmount,tokenAmount,tokenName,timestamp,hash
"Bitcoin Up or Down - May 18, 12:55AM-1:00AM ET",Buy,3.16001,3.22,Up,1779080336,x
"Bitcoin Up or Down - May 18, 12:10AM-12:15AM ET",Buy,3.14391,5.18,Up,1779077564,x
"Bitcoin Up or Down - May 17, 11:40PM-11:45PM ET",Buy,3.28684,4.15,Up,1779075751,x
"Bitcoin Up or Down - May 17, 11:25PM-11:30PM ET",Buy,3.00493,4.04,Up,1779074916,x
"Bitcoin Up or Down - May 17, 11:20PM-11:25PM ET",Buy,2.96048,3.2,Up,1779074610,x
"Bitcoin Up or Down - May 17, 10:55PM-11:00PM ET",Buy,3.32966,78,Down,1779073120,x
"Bitcoin Up or Down - May 17, 10:50PM-10:55PM ET",Buy,3.51557,3.8,Down,1779072784,x
"Bitcoin Up or Down - May 17, 10:45PM-10:50PM ET",Buy,3.7242,4.76,Up,1779072511,x
"Bitcoin Up or Down - May 17, 10:40PM-10:45PM ET",Buy,3.66432,17.35,Up,1779072216,x
"Bitcoin Up or Down - May 17, 10:35PM-10:40PM ET",Buy,3.91924,4.37,Down,1779071888,x
"Bitcoin Up or Down - May 17, 10:30PM-10:35PM ET",Buy,3.98223,5.98,Down,1779071524,x
"Bitcoin Up or Down - May 17, 10:25PM-10:30PM ET",Buy,3.87692,11.93,Down,1779071292,x
"Bitcoin Up or Down - May 17, 10:20PM-10:25PM ET",Buy,3.62659,3.92,Down,1779070929,x
"Bitcoin Up or Down - May 17, 10:15PM-10:20PM ET",Buy,3.70985,4.01,Down,1779070656,x
"Bitcoin Up or Down - May 17, 10:10PM-10:15PM ET",Buy,3.54442,7.53,Up,1779070425,x
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET",Buy,1.04722,49,Down,1779069501,x
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET",Buy,0.9012,45.06,Down,1779069501,x
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET",Buy,0.4,20,Down,1779069501,x
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET",Buy,0.4,20,Down,1779069501,x
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET",Buy,0.8088,40.44,Down,1779069501,x
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET",Buy,1.04722,49,Down,1779069496,x
"Bitcoin Up or Down - May 17, 9:35PM-9:40PM ET",Buy,1.494,2.49,Down,1779068362,x
"Bitcoin Up or Down - May 17, 9:35PM-9:40PM ET",Buy,2.796,4.66,Down,1779068360,x
"Bitcoin Up or Down - May 17, 9:25PM-9:30PM ET",Buy,3.718979,5.275361,Down,1779067646,x
"Bitcoin Up or Down - May 17, 9:20PM-9:25PM ET",Buy,3.769939,7.42857,Down,1779067331,x
"Bitcoin Up or Down - May 17, 9:10PM-9:15PM ET",Buy,4.160559,6.639343,Up,1779066633,x
"Bitcoin Up or Down - May 17, 9:00PM-9:05PM ET",Buy,3.998368,4.1134,Down,1779066227,x
"Bitcoin Up or Down - May 17, 8:50PM-8:55PM ET",Buy,1.063689,11.11111,Up,1779065629,x
"Bitcoin Up or Down - May 17, 8:40PM-8:45PM ET",Buy,1.001382,1.0204,Down,1779065009,x
"Bitcoin Up or Down - May 17, 8:35PM-8:40PM ET",Buy,1.0644,12.5,Down,1779064698,x
"Bitcoin Up or Down - May 17, 8:30PM-8:35PM ET",Buy,1.002063,1.0309,Down,1779064442,x
"Bitcoin Up or Down - May 17, 8:25PM-8:30PM ET",Buy,1.021689,1.449274,Down,1779064090,x
"Bitcoin Up or Down - May 17, 8:00PM-8:05PM ET",Buy,1.0686,50,Up,1779062633,x
"Bitcoin Up or Down - May 17, 3:05AM-3:10AM ET",Buy,1.038489,2.222221,Up,1779001710,x"""

rows = list(csv.DictReader(io.StringIO(raw)))

from collections import defaultdict
mkts = defaultdict(list)
for r in rows:
    mkts[r['marketName']].append(r)

# Confirmed outcomes: which direction WON each window
outcomes = {
    '3:05AM':  '?',   # early test, unknown
    '8:00PM': 'Down', # bot bought Up -> LOSS
    '8:25PM': 'Down', # WIN
    '8:30PM': 'Down', # WIN
    '8:35PM': 'Up',   # bot bought Down -> LOSS
    '8:40PM': 'Down', # WIN
    '8:50PM': 'Down', # bot bought Up -> LOSS
    '9:00PM': 'Down', # WIN
    '9:10PM': 'Down', # bot bought Up -> LOSS
    '9:20PM': 'Down', # WIN
    '9:25PM': 'Down', # WIN
    '9:35PM': 'Up',   # bot bought Down -> LOSS
    '9:55PM': 'Up',   # bot bought Down -> LOSS (multiple fills)
    '10:10PM':'Down', # bot bought Up -> LOSS
    '10:15PM':'Down', # WIN
    '10:20PM':'Down', # WIN
    '10:25PM':'Up',   # bot bought Down -> LOSS
    '10:30PM':'Down', # WIN
    '10:35PM':'Down', # WIN
    '10:40PM':'Down', # bot bought Up -> LOSS
    '10:45PM':'Down', # bot bought Up -> LOSS
    '10:50PM':'Down', # WIN
    '10:55PM':'Up',   # bot bought Down -> LOSS
    '11:20PM':'Up',   # WIN
    '11:25PM':'Up',   # WIN
    '11:40PM':'Up',   # WIN
    '12:10AM':'Up',   # WIN
    '12:55AM':'?',    # not yet resolved
}

total_u=0; total_pnl=0; wins=0; losses=0
print(f"{'Time':<12} {'Tok':4} {'USDC':>6} {'Shares':>8} {'c/sh':>6}  {'Result':<5}  {'PnL':>8}")
print('-'*56)

for name, trades in sorted(mkts.items(), key=lambda x: x[1][0]['timestamp']):
    tu  = sum(float(t['usdcAmount']) for t in trades)
    tt  = sum(float(t['tokenAmount']) for t in trades)
    tok = trades[0]['tokenName']
    pr  = tu/tt if tt else 0
    key = next((k for k in outcomes if k in name), None)
    out = outcomes.get(key, '?')

    if out == '?':
        pnl=0; res='???'
    else:
        won = (tok == out)
        pnl = tt - tu if won else -tu
        if won: wins+=1
        else:   losses+=1
        res = 'WIN' if won else 'LOSS'

    total_u   += tu
    total_pnl += pnl
    print(f"{(key or '?'):<12} {tok:4} ${tu:>5.2f}  {tt:>8.2f}  {pr*100:>5.1f}c  {res:<5}  {pnl:>+7.2f}")

print('-'*56)
print(f"{'TOTAL':<12} {'':4} ${total_u:>5.2f}  {'':>8}  {'':>6}  {wins}W/{losses}L  {total_pnl:>+7.2f}")
print()

bot_pnl = 11.83
print(f"Bot internal PnL (inflated):  +${bot_pnl:.2f}")
print(f"REAL PnL (from Polymarket):   {total_pnl:>+7.2f}")
print(f"Overcount error:               +${bot_pnl - total_pnl:.2f}")
print()
print(f"Total USDC wagered: ${total_u:.2f}")
print(f"Win rate: {wins}/{wins+losses} = {wins/(wins+losses)*100:.0f}%")

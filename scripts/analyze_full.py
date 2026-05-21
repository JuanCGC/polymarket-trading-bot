import csv, io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

raw = """"marketName","action","usdcAmount","tokenAmount","tokenName","timestamp","hash"
"Bitcoin Up or Down - May 18, 1:20AM-1:25AM ET","Buy","3.11385","6.81","Down","1779081725","x"
"Bitcoin Up or Down - May 18, 1:15AM-1:20AM ET","Redeem","3.19","3.19","","1779081632","x"
"Bitcoin Up or Down - May 18, 1:15AM-1:20AM ET","Buy","3.01119","3.19","Down","1779081487","x"
"Bitcoin Up or Down - May 18, 1:10AM-1:15AM ET","Buy","3.35025","4.13","Up","1779081142","x"
"Bitcoin Up or Down - May 18, 12:55AM-1:00AM ET","Redeem","3.22","3.22","","1779080437","x"
"Bitcoin Up or Down - May 18, 12:55AM-1:00AM ET","Buy","3.16001","3.22","Up","1779080336","x"
"Bitcoin Up or Down - May 18, 12:10AM-12:15AM ET","Redeem","5.18","5.18","","1779077732","x"
"Bitcoin Up or Down - May 18, 12:10AM-12:15AM ET","Buy","3.14391","5.18","Up","1779077564","x"
"Bitcoin Up or Down - May 17, 11:40PM-11:45PM ET","Redeem","4.15","4.15","","1779075938","x"
"Bitcoin Up or Down - May 17, 11:40PM-11:45PM ET","Buy","3.28684","4.15","Up","1779075751","x"
"Bitcoin Up or Down - May 17, 11:25PM-11:30PM ET","Redeem","4.04","4.04","","1779075070","x"
"Bitcoin Up or Down - May 17, 11:25PM-11:30PM ET","Buy","3.00493","4.04","Up","1779074916","x"
"Bitcoin Up or Down - May 17, 11:20PM-11:25PM ET","Redeem","3.2","3.2","","1779074730","x"
"Bitcoin Up or Down - May 17, 11:20PM-11:25PM ET","Buy","2.96048","3.2","Up","1779074610","x"
"Bitcoin Up or Down - May 17, 10:55PM-11:00PM ET","Buy","3.32966","78","Down","1779073120","x"
"Bitcoin Up or Down - May 17, 10:50PM-10:55PM ET","Redeem","3.8","3.8","","1779072933","x"
"Bitcoin Up or Down - May 17, 10:50PM-10:55PM ET","Buy","3.51557","3.8","Down","1779072784","x"
"Bitcoin Up or Down - May 17, 10:45PM-10:50PM ET","Buy","3.7242","4.76","Up","1779072511","x"
"Bitcoin Up or Down - May 17, 10:40PM-10:45PM ET","Buy","3.66432","17.35","Up","1779072216","x"
"Bitcoin Up or Down - May 17, 10:35PM-10:40PM ET","Redeem","4.37","4.37","","1779072035","x"
"Bitcoin Up or Down - May 17, 10:35PM-10:40PM ET","Buy","3.91924","4.37","Down","1779071888","x"
"Bitcoin Up or Down - May 17, 10:30PM-10:35PM ET","Redeem","5.98","5.98","","1779071733","x"
"Bitcoin Up or Down - May 17, 10:30PM-10:35PM ET","Buy","3.98223","5.98","Down","1779071524","x"
"Bitcoin Up or Down - May 17, 10:25PM-10:30PM ET","Buy","3.87692","11.93","Down","1779071292","x"
"Bitcoin Up or Down - May 17, 10:20PM-10:25PM ET","Redeem","3.92","3.92","","1779071136","x"
"Bitcoin Up or Down - May 17, 10:20PM-10:25PM ET","Buy","3.6265899999999998","3.92","Down","1779070929","x"
"Bitcoin Up or Down - May 17, 10:15PM-10:20PM ET","Redeem","4.01","4.01","","1779070833","x"
"Bitcoin Up or Down - May 17, 10:15PM-10:20PM ET","Buy","3.70985","4.01","Down","1779070656","x"
"Bitcoin Up or Down - May 17, 10:10PM-10:15PM ET","Buy","3.54442","7.53","Up","1779070425","x"
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET","Buy","0.4","20","Down","1779069501","x"
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET","Buy","0.9012","45.06","Down","1779069501","x"
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET","Buy","0.4","20","Down","1779069501","x"
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET","Buy","0.4","20","Down","1779069501","x"
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET","Buy","0.8088","40.44","Down","1779069501","x"
"Bitcoin Up or Down - May 17, 9:55PM-10:00PM ET","Buy","1.04722","49","Down","1779069496","x"
"Bitcoin Up or Down - May 17, 9:35PM-9:40PM ET","Buy","1.494","2.49","Down","1779068362","x"
"Bitcoin Up or Down - May 17, 9:35PM-9:40PM ET","Buy","2.796","4.66","Down","1779068360","x"
"Bitcoin Up or Down - May 17, 9:25PM-9:30PM ET","Redeem","5.275361","5.275361","","1779067839","x"
"Bitcoin Up or Down - May 17, 9:25PM-9:30PM ET","Buy","3.718979","5.275361","Down","1779067646","x"
"Bitcoin Up or Down - May 17, 9:20PM-9:25PM ET","Redeem","7.42857","7.42857","","1779067533","x"
"Bitcoin Up or Down - May 17, 9:20PM-9:25PM ET","Buy","3.769939","7.42857","Down","1779067331","x"
"Bitcoin Up or Down - May 17, 9:10PM-9:15PM ET","Buy","4.160559","6.639343","Up","1779066633","x"
"Bitcoin Up or Down - May 17, 9:00PM-9:05PM ET","Redeem","4.1134","4.1134","","1779066329","x"
"Bitcoin Up or Down - May 17, 9:00PM-9:05PM ET","Buy","3.998368","4.1134","Down","1779066227","x"
"Bitcoin Up or Down - May 17, 8:50PM-8:55PM ET","Buy","1.0636889999999999","11.11111","Up","1779065629","x"
"Deposited funds","Deposit","64.755359","64.755359","USDC","1779065595","x"
"Bitcoin Up or Down - May 17, 8:40PM-8:45PM ET","Redeem","1.0204","1.0204","","1779065177","x"
"Bitcoin Up or Down - May 17, 8:40PM-8:45PM ET","Buy","1.001382","1.0204","Down","1779065009","x"
"Bitcoin Up or Down - May 17, 8:35PM-8:40PM ET","Buy","1.0644","12.5","Down","1779064698","x"
"Bitcoin Up or Down - May 17, 8:30PM-8:35PM ET","Redeem","1.0309","1.0309","","1779064531","x"
"Bitcoin Up or Down - May 17, 8:30PM-8:35PM ET","Buy","1.002063","1.0309","Down","1779064442","x"
"Bitcoin Up or Down - May 17, 8:25PM-8:30PM ET","Redeem","1.449274","1.449274","","1779064230","x"
"Bitcoin Up or Down - May 17, 8:25PM-8:30PM ET","Buy","1.021689","1.449274","Down","1779064090","x"
"Bitcoin Up or Down - May 17, 8:00PM-8:05PM ET","Buy","1.0686","50","Up","1779062633","x"
"Deposited funds","Deposit","18.920361","18.920361","USDC","1779003075","x"
"Withdrew funds","Withdraw","18.920361","18.920361","USDC","1779002832","x"
"Bitcoin Up or Down - May 17, 3:05AM-3:10AM ET","Redeem","0","0","","1779001876","x"
"Bitcoin Up or Down - May 17, 3:05AM-3:10AM ET","Buy","1.038489","2.222221","Up","1779001710","x"
"Deposited funds","Deposit","19.95885","19.95885","USDC","1778998880","x"
"""

rows = list(csv.DictReader(io.StringIO(raw)))

# Separate deposits/withdrawals from trades
deposits   = sum(float(r['usdcAmount']) for r in rows if r['action']=='Deposit')
withdrawals= sum(float(r['usdcAmount']) for r in rows if r['action']=='Withdraw')
trades     = [r for r in rows if r['action'] in ('Buy','Redeem')]

# Group by market
from collections import defaultdict
mkts = defaultdict(lambda: {'buys':0.0,'redeems':0.0,'pending':False,'tok':''})
for r in trades:
    name = r['marketName']
    amt  = float(r['usdcAmount'])
    if r['action'] == 'Buy':
        mkts[name]['buys']   += amt
        mkts[name]['tok']     = r['tokenName']
    else:
        mkts[name]['redeems']+= amt

total_bought=0; total_redeemed=0
wins=0; losses=0; pending=0
print(f"{'Market':<42} {'Tok':4} {'Spent':>7} {'Redeemed':>9} {'PnL':>8} {'Result'}")
print('-'*78)

for name, d in sorted(mkts.items(), key=lambda x: x[0]):
    b = d['buys']; r = d['redeems']; tok = d['tok']
    pnl = r - b
    total_bought   += b
    total_redeemed += r
    short = name.replace('Bitcoin Up or Down - May 17, ','17/')
    short = short.replace('Bitcoin Up or Down - May 18, ','18/')
    short = short.replace(' ET','')

    if r == 0 and b > 0:
        res = 'PENDING' if b > 0 else '???'
        pending += 1
    elif r == 0 and b == 0:
        res = 'REDEEM-ZERO'  # lost, redeem was 0
        losses += 1
    elif pnl > 0.01:
        res = 'WIN'; wins += 1
    elif pnl < -0.01:
        res = 'LOSS'; losses += 1
    else:
        res = 'BREAKEVEN'; wins += 1

    print(f"{short:<42} {tok:4} ${b:>6.2f}  ${r:>8.4f}  {pnl:>+7.4f}  {res}")

print('-'*78)
net_trading = total_redeemed - total_bought
print(f"{'TOTAL TRADING':<42} {'':4} ${total_bought:>6.2f}  ${total_redeemed:>8.4f}  {net_trading:>+7.4f}")
print()
print(f"Deposits:    +${deposits:.2f}")
print(f"Withdrawals: -${withdrawals:.2f}")
print(f"Net deposits: +${deposits - withdrawals:.2f}")
print()
print(f"TRADING PnL:  {net_trading:>+.4f}")
print(f"Wins: {wins}  Losses: {losses}  Pending: {pending}")
print(f"Win rate: {wins}/{wins+losses} = {wins/(wins+losses)*100:.0f}%" if wins+losses else "")
print()

# pending markets still need resolution
pending_value = sum(d['buys'] for d in mkts.values() if d['redeems']==0 and d['buys']>0)
print(f"Capital in pending positions: ${pending_value:.2f}")
print(f"If ALL pending LOSE: final PnL = {net_trading - 0:.2f} (already counted as 0)")
print(f"If ALL pending WIN (1:1):    final PnL = {net_trading + pending_value:.2f} (approx)")

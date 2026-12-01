import sys; sys.argv=["x","holdout"]
import pandas as pd, numpy as np, research as R
pd.set_option("display.width",250)
def r_dog(s,k,lo,hi,**_):
    fv=R.fav_at(s,k)
    if not fv: return
    x=s[k]; side="no" if fv[0]=="yes" else "yes"
    ask=x[1] if side=="yes" else 1-x[0]
    if lo<=ask<hi: return side,ask,R.TAKER
def all_trades(kind,fn,p,coin=None):
    rows=[]
    for m in R.by_kind[kind]:
        if coin and m["coin"]!=coin: continue
        t=fn(R.series[m["ticker"]],**p)
        if t:
            side,px,rate=t; won=side==m["result"]
            rows.append((m["coin"],m["event"],m["close_ts"],px,won,(1-px if won else -px)-R.fee(px,rate)))
    return pd.DataFrame(rows,columns=["coin","event","ts","px","won","pnl"])
def show(name,d):
    if d.empty: print(name,"no trades"); return
    d=d.copy(); d["day"]=pd.to_datetime(d.ts,unit="s").dt.date; dd=d.groupby("day").pnl.sum()
    print(f"{name:55s} n={len(d):4d} wins={int(d.won.sum()):4d} losses={int((~d.won).sum()):3d} avgpx={d.px.mean():.3f} edge={d.pnl.mean()*100:+.2f}c pnl(10ct)=${d.pnl.sum()*10:7.2f} days+ {int((dd>0).sum())}/{len(dd)}")
print("HOLDOUT window:", pd.to_datetime(min(m['close_ts'] for m in R.markets),unit='s'), "->", pd.to_datetime(max(m['close_ts'] for m in R.markets),unit='s'))
print("\n-- Rule A: HYPE hourly range, buy YES bracket 3-15c (all brackets in band)")
for k in (20,25,30,35):
    show(f"HYPE range T-{k}", all_trades("1h_range",r_dog,dict(k=k,lo=0.03,hi=0.15),"HYPE"))
print("\n-- Rule A on other coins (control)")
for c in ("BTC","ETH","SOL","XRP","DOGE"):
    show(f"{c} range T-30", all_trades("1h_range",r_dog,dict(k=30,lo=0.03,hi=0.15),c))
print("\n-- Rule B: hourly above/below favorite 97-99.5c, 1 per hour (lowest-priced qualifier)")
for k in (20,30):
    for c in ("XRP","DOGE","BTC","ETH","SOL","BNB","HYPE"):
        d=all_trades("1h_dir",R.r_late,dict(k=k,lo=0.97,hi=0.995),c)
        if not d.empty: d=d.sort_values("px").groupby("event",as_index=False).first()
        show(f"{c} above/below T-{k}",d)

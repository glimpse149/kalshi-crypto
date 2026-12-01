import sys, importlib, pandas as pd
pd.set_option("display.width",250)
res=[]
for ds in ("data","holdout"):
    sys.argv=["x",ds]
    if "research" in sys.modules: del sys.modules["research"]
    import research as R
    for coin in ("HYPE",):
        ms=[m for m in R.by_kind["1h_range"] if m["coin"]==coin]
        for k in (30,):
            for lo,hi in ((0.05,0.20),(0.08,0.25),(0.08,0.20)):
                rows=[]
                for m in ms:
                    s=R.series[m["ticker"]]; fv=R.fav_at(s,k)
                    if not fv or fv[0]!="no": continue   # bracket is an underdog -> buy YES
                    ask=s[k][1]
                    if lo<=ask<hi:
                        won=m["result"]=="yes"
                        rows.append((m["event"],m["close_ts"],ask,won,(1-ask if won else -ask)-R.fee(ask,0.07)))
                d=pd.DataFrame(rows,columns=["event","ts","px","won","pnl"])
                if d.empty: continue
                d["day"]=pd.to_datetime(d.ts,unit="s").dt.date
                dd=d.groupby("day").pnl.sum()
                res.append(dict(ds=ds,coin=coin,k=k,band=f"{lo:.2f}-{hi:.2f}",n=len(d),per_hr=len(d)/d.event.nunique(),
                    winrate=d.won.mean(),avgpx=d.px.mean(),edge_c=d.pnl.mean()*100,pnl=d.pnl.sum()*10,
                    days_pos=f"{(dd>0).sum()}/{len(dd)}",per_day=d.pnl.sum()*10/len(dd)))
r=pd.DataFrame(res)
p=r.pivot_table(index=["coin","k","band"],columns="ds",values=["edge_c","pnl","per_day"]).round(2)
print(p.to_string())
print(r[(r.coin=="HYPE")&(r.k==30)].round(3).to_string(index=False))

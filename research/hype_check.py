import pandas as pd, numpy as np, research as R
pd.set_option("display.width",250)
def r_dog(s,k,lo,hi,**_):
    fv=R.fav_at(s,k)
    if not fv: return
    x=s[k]; side="no" if fv[0]=="yes" else "yes"
    ask = x[1] if side=="yes" else 1-x[0]
    if lo<=ask<hi: return side, ask, R.TAKER
mk={m["ticker"]:m for m in R.markets}
for k in (20,25,30,35):
    rows=[]
    for m in R.by_kind["1h_range"]:
        if m["coin"]!="HYPE": continue
        t=r_dog(R.series[m["ticker"]],k,0.03,0.15)
        if t:
            side,px,rate=t; won=side==m["result"]
            rows.append((m["event"],m["ticker"],m["close_ts"],side,px,won,(1-px if won else -px)-R.fee(px,rate),m["volume"],m["series"]))
    d=pd.DataFrame(rows,columns=["event","ticker","ts","side","px","won","pnl","vol","series"])
    d["day"]=pd.to_datetime(d.ts,unit="s").dt.date
    print(f"\n=== HYPE range T-{k} 3-15c, ALL brackets in band: n={len(d)} events={d.event.nunique()} wins={d.won.sum()} winrate={d.won.mean():.3f} avgpx={d.px.mean():.3f} edge={d.pnl.mean()*100:+.2f}c pnl(10ct)=${d.pnl.sum()*10:.0f}")
    print("sides:",d.side.value_counts().to_dict(), "series:", d.series.value_counts().to_dict())
    one=d.sort_values("px",ascending=False).groupby("event").first()
    print(f"one per event (closest to money): n={len(one)} winrate={one.won.mean():.3f} edge={one.pnl.mean()*100:+.2f}c pnl=${one.pnl.sum()*10:.0f}")
    dd=d.groupby("day").pnl.sum()*10
    print("days positive:",(dd>0).sum(),"/",len(dd),"| best day $%.0f, worst $%.0f, pnl without best 2 days $%.0f"%(dd.max(),dd.min(),dd.sum()-dd.nlargest(2).sum()))
    print("market volume (contracts) median %.0f, 10th pct %.0f"%(d.vol.median(), d.vol.quantile(.1)))
    d["hr"]=(d.ts//3600)%24
    print("by session: us", round(d[(d.hr>=13)&(d.hr<22)].pnl.sum()*10), "off", round(d[~((d.hr>=13)&(d.hr<22))].pnl.sum()*10))

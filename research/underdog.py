import pandas as pd, numpy as np, research as R
pd.set_option("display.width",250)
t0=R.t_end-21*86400
def r_dog(s,k,lo,hi,**_):
    fv=R.fav_at(s,k)
    if not fv: return
    x=s[k]; side="no" if fv[0]=="yes" else "yes"
    ask = x[1] if side=="yes" else 1-x[0]
    if lo<=ask<hi: return side, ask, R.TAKER
rows=[]
for kind,ks in (("15m",(1,2,3,5,7,10)),("1h_dir",(3,5,10,15,20,30)),("1h_range",(5,10,15,20,30))):
    for k in ks:
        for lo,hi in ((0.01,0.03),(0.02,0.05),(0.03,0.08),(0.05,0.15)):
            df=R.trades_for(kind,r_dog,dict(k=k,lo=lo,hi=hi))
            if df.empty: continue
            # for underdogs pick ONE per event: highest-priced (closest to money) -> undo trades_for's lowest pick
            df["wk"]=((df.ts-t0)//(7*86400)).clip(0,2)
            for coin,d in list(df.groupby("coin"))+[("ALL",df)]:
                if len(d)<40: continue
                wk=d.groupby("wk").pnl.sum().reindex([0,1,2],fill_value=0)*10
                rows.append(dict(kind=kind,k=k,band=f"{lo}-{hi}",coin=coin,n=len(d),wins=int(d.won.sum()),
                    avgpx=d.px.mean(),winrate=d.won.mean(),edge_c=d.pnl.mean()*100,w1=wk[0],w2=wk[1],w3=wk[2],
                    weeks_pos=int((wk>0).sum()),pnl=d.pnl.sum()*10))
u=pd.DataFrame(rows); u.to_csv("data/underdog.csv",index=False)
print("3/3 rate by coin:"); print(u[u.coin!="ALL"].groupby(["coin","kind"]).weeks_pos.apply(lambda x:(x==3).mean()).unstack().round(2))
print("mean edge by coin:"); print(u[u.coin!="ALL"].groupby(["coin","kind"]).edge_c.mean().unstack().round(2))
print(u[u.coin=="HYPE"].round(3).to_string(index=False))

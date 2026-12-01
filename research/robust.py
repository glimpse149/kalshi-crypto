import json, math, sys
import pandas as pd, numpy as np
import research as R
t0 = R.t_end - 21*86400
out=[]
for kind, grid in (("15m", R.GRID_15), ("1h_dir", R.GRID_H), ("1h_range", R.GRID_H)):
    for fam, fn, p in grid:
        df = R.trades_for(kind, fn, p)
        if df.empty: continue
        df["wk"] = ((df.ts - t0)//(7*86400)).clip(0,2)
        for sess, sf in R.SESSIONS.items():
            d0 = df[df.hour.map(sf)]
            for coin, d in list(d0.groupby("coin")) + [("ALL", d0)]:
                if len(d) < 60: continue
                wk = d.groupby("wk").pnl.sum().reindex([0,1,2], fill_value=0)*10
                out.append(dict(kind=kind, family=fam, params=json.dumps(p), session=sess, coin=coin,
                    n=len(d), losses=int((~d.won).sum()), avgpx=d.px.mean(), pnl=d.pnl.sum()*10,
                    edge_c=d.pnl.mean()*100, w1=wk[0], w2=wk[1], w3=wk[2],
                    weeks_pos=int((wk>0).sum()), per_day=d.pnl.sum()*10/21))
pd.DataFrame(out).to_csv("data/robust.csv", index=False)
print(len(out))

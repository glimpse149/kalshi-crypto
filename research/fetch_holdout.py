import json, os, sys, time
from concurrent.futures import ThreadPoolExecutor
import backtest as bt
OUT="holdout"; os.makedirs(OUT+"/candles",exist_ok=True)
now=int(time.time()); lo=now-36*86400; hi=now-21*86400-3600
SER=[("KXHYPE","HYPE","1h_range"),("KXXRPD","XRP","1h_dir"),("KXDOGED","DOGE","1h_dir"),
     ("KXBTCD","BTC","1h_dir"),("KXETHD","ETH","1h_dir"),("KXSOLD","SOL","1h_dir"),("KXBNBD","BNB","1h_dir"),("KXHYPED","HYPE","1h_dir"),
     ("KXBTC","BTC","1h_range"),("KXETH","ETH","1h_range"),("KXSOL","SOL","1h_range"),("KXXRP","XRP","1h_range"),("KXDOGE","DOGE","1h_range")]
markets=[]
for s,c,k in SER:
    ms=bt.fetch_settled_markets(s,lo,hi); n=0
    for m in ms:
        if m.get("result") not in ("yes","no"): continue
        if bt.ts(m["close_time"])-bt.ts(m["open_time"])>4200: continue
        if (bt.num(m,"volume") or 0)<=0: continue
        markets.append({"ticker":m["ticker"],"series":s,"coin":c,"kind":k,"open_ts":bt.ts(m["open_time"]),
            "close_ts":bt.ts(m["close_time"]),"result":m["result"],"event":m.get("event_ticker"),"volume":bt.num(m,"volume")}); n+=1
    print(s,n,file=sys.stderr)
json.dump(markets,open(OUT+"/markets.json","w"))
from collections import defaultdict
g=defaultdict(list)
for m in markets: g[m["close_ts"]].append(m)
bt.get.__defaults__=(0.0,6)
def work(it):
    close,ms=it
    c=bt.fetch_candles_batch([m["ticker"] for m in ms],close-42*60,close)
    json.dump(c,open(f"{OUT}/candles/{close}_0.json","w"))
with ThreadPoolExecutor(6) as ex: list(ex.map(work,sorted(g.items())))
print("done",len(g),file=sys.stderr)

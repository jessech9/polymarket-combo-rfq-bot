import sys, pathlib, numpy as np, pandas as pd
ROOT=pathlib.Path.home()/"Downloads/totalis-takehome"; sys.path.insert(0,str(ROOT))
from rfqbot.state import MarketState
from rfqbot.backtest import hours, settle_info, NORM
state=MarketState(pd.read_parquet(NORM/"markets"/"latest.parquet"))
st=pd.read_parquet(NORM/"settle"/"latest.parquet")
S={r.market:(r.y0,None if pd.isna(r.resolved_ms) else int(r.resolved_ms)) for r in st.itertuples()}
D=pd.read_parquet(ROOT/"experiments/markouts/markouts_dec8_11.parquet")
H=hours("trades"); T=pd.concat(pd.read_parquet(f,columns=["rfq_id","condition_id","legs"]) for s,f in H.items() if "20261208-20"<=s<"20261211-21")
D=D.merge(T,on="rfq_id"); D=D[~D.inplay & D.short & (D.fair0>=0.002)].copy()
out=[]
for r in D.itertuples():
    L=[(p,state.pos[p][0].id,state.pos[p][1],None,state.pos[p][0].game) for p in r.legs if p in state.pos]
    si=settle_info(L,S) if len(L)==len(r.legs) else None
    out.append(np.nan if si is None or si[1] is None else float(si[1]))
D["hit"]=out
D["w"]=np.where(D.t_ms<pd.Timestamp("2026-12-10",tz="UTC").value//10**6,"dev","test")
print(D.groupby("w").agg(trades=("hit","size"),settled=("hit",lambda x:x.notna().mean())).round(2))
D=D[D.hit.notna()]
D["prem"]=D.price/D.fair0-1
D.to_parquet("curve_data.parquet")
D["fb"]=pd.cut(D.fair0,[0,.05,.1,.15,.25,.5,1])
for m in [0.03,0.06,0.10,0.15,0.25]:
    W=D[D.prem>=m]                       # trades a quote at fair*(1+m) would have won (we are at or below the price)
    p=W.fair0*(1+m)
    W=W.assign(ev=(p-W.hit)/(1-p), mod=(p-W.fair0)/(1-p))   # P&L per $ of max loss, actual vs model
    print(f"\nmargin {m:.0%}: P&L per $1 max loss (actual / model-expected), n = would-win trades")
    print(W.groupby(["fb","w"],observed=True).agg(n=("ev","size"),actual=("ev","mean"),model=("mod","mean"),hit=("hit","mean"),fair=("fair0","mean")).round(3).unstack("w").to_string())

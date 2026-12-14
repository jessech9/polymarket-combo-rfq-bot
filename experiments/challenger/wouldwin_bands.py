import numpy as np, pandas as pd
D=pd.read_parquet("curve_data.parquet")
D["fb"]=pd.cut(D.fair0,[0,.02,.05,.08,.1,.125,.15,.2,.25,.35,.5,1])
def cl(g):   # mean and combo-clustered se of P&L per $ max loss
    c=g.groupby("condition_id").ev.agg(["sum","size"])
    m=c["sum"].sum()/c["size"].sum()
    r=c["sum"]-m*c["size"]; se=np.sqrt((r**2).sum())/c["size"].sum()
    return pd.Series({"n":len(g),"combos":len(c),"pnl_per$":m,"se":se,"t":m/se if se>0 else np.nan})
for m in [0.03,0.06]:
    W=D[D.prem>=m].copy(); p=W.fair0*(1+m); W["ev"]=(p-W.hit)/(1-p)
    print(f"\nmargin {m:.0%}, dev+test pooled (all would-win pre-game trades), clustered by combo")
    print(W.groupby("fb",observed=True).apply(cl).round(3).to_string())
    for w in ["dev","test"]:
        x=W[W.w==w]; print(w, x.groupby("fb",observed=True).apply(cl)["pnl_per$"].round(3).to_dict())

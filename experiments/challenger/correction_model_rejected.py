"""REJECTED (2026-12-12): learned hit-rate correction (logistic on fair band, sport, same-game, legs, correlation adjustment),
trained on market-wide would-win trades at 6% margin. Out of sample it did not beat the plain 8-25% band rule and failed
entirely when fit on test and judged on dev; sport coefficients flipped sign between windows (overfit). v2b unchanged.
Input: curve_data.parquet built by the curve script (market-wide settled pre-game trades, Dec 8-11)."""
import numpy as np, pandas as pd
from sklearn.linear_model import LogisticRegression
D=pd.read_parquet("curve_data.parquet"); M=0.06
W=D[D.prem>=M].copy()                                    # trades a quote at fair*(1+6%) would have won
W["p"]=W.fair0*(1+M); W["ev"]=(W.p-W.hit)/(1-W.p)
lg=lambda x:np.log(np.clip(x,1e-4,1-1e-4)/(1-np.clip(x,1e-4,1-1e-4)))
SP=["soccer","basketball","esports","mixed"]
def X(d):
    f=d.fair0
    cols={"logit_fair":lg(f),"band8_25":((f>=.08)&(f<.25)).astype(float),"band25_50":((f>=.25)&(f<.5)).astype(float),
          "same_game":d.same_game.astype(float),"log_legs":np.log(d.n_legs),"corr_adj":np.log(np.clip(f,1e-4,1)/np.clip(d.indep,1e-4,1))}
    for s in SP: cols["sp_"+s]=(d.sport==s).astype(float)
    return pd.DataFrame(cols)
def cl(g):
    c=g.groupby("condition_id").ev.agg(["sum","size"]); m=c["sum"].sum()/c["size"].sum()
    se=np.sqrt(((c["sum"]-m*c["size"])**2).sum())/c["size"].sum(); return m,se,len(g)
def run(tr,te,name):
    A,B=W[W.w==tr],W[W.w==te]
    mdl=LogisticRegression(C=1.0,max_iter=2000).fit(X(A),A.hit)
    ph=mdl.predict_proba(X(B))[:,1]; evh=(B.p-ph)/(1-B.p)
    keep=evh>=0; band=(B.fair0>=.08)&(B.fair0<.25)
    print(f"\n== fit on {tr}, judged on {te} (would-win trades at 6% margin; P&L per $1 max loss, clustered se)")
    for lab,mask in [("all trades",np.ones(len(B),bool)),("model KEEPS",keep),("model REFUSES",~keep),("band rule keeps",~band),("band rule refuses",band)]:
        m,se,n=cl(B[mask]); print(f"  {lab:18s} n={n:5d}  {m:+.4f} ± {se:.4f}")
    print("  coefficients:",dict(zip(X(A).columns,np.round(mdl.coef_[0],2))))
run("dev","test","a"); run("test","dev","b")

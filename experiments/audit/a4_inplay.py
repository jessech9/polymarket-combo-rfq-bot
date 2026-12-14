import pandas as pd, numpy as np
Q = pd.read_parquet("out/quotes_audit_base.parquet")
rej = Q[Q.reason == "game in play (leg prices too slow)"][["rfq_id", "t_ms"]]
R = pd.concat([pd.read_parquet(f"data/norm/requests/{h}.parquet", columns=["rfq_id", "legs"], filters=[("rfq_id", "in", list(rej.rfq_id))]) for h in ("20261208-20", "20261208-21")])
mk = pd.read_parquet("data/norm/markets/latest.parquet")
st = dict(zip(mk.pos, pd.to_datetime(mk.start, utc=True, errors="coerce").astype("int64") // 10**6))
fam = dict(zip(mk.pos, mk.family)); lg = dict(zip(mk.pos, mk.league))
x = rej.merge(R, on="rfq_id")
ages, fams = [], []
for t, legs in zip(x.t_ms, x.legs):
    a = [(t - st[p]) / 3.6e6 for p in legs if p in st]
    m = max(a); ages.append(m)
    fams.append([(fam[p], lg[p]) for p in legs if p in st and (t - st[p]) / 3.6e6 == m][0])
ages = pd.Series(ages)
print("hours since start of the most-started leg:", ages.describe(percentiles=[.5, .9, .95, .99]).round(2).to_dict())
print("share with > 4h since 'start':", float((ages > 4).mean()))
print(pd.Series([f for f, a in zip(fams, ages) if a > 4]).value_counts().head(10))

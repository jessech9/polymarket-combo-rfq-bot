import pandas as pd, numpy as np
st = pd.read_parquet("data/norm/settle/latest.parquet")
mk = pd.read_parquet("data/norm/markets/latest.parquet")
mk0 = mk[mk.side == 0][["market", "start", "end", "fetched_ms", "family"]]
x = st.merge(mk0, on="market")
x["start_ms"] = pd.to_datetime(x.start, utc=True, errors="coerce").astype("int64") // 10**6
print("resolved:", len(st), "y0 counts:", st.y0.value_counts().to_dict(), "resolved_ms null:", int(st.resolved_ms.isna().sum()))
d = (x.resolved_ms - x.start_ms) / 3.6e6
print("resolved - start (h):", d.describe().round(2).to_dict())
print("resolved before start:", int((d < 0).sum()))
print(x[d < 0][["family", "start", "resolved_ms", "y0"]].head())
# how often does gameStartTime come from startDate (creation) -> 'in play' always
print("start == startDate-like (> 2 days before end):",
      int(((pd.to_datetime(x.end, utc=True, errors='coerce') - pd.to_datetime(x.start, utc=True, errors='coerce')).dt.total_seconds() > 2*86400).sum()))

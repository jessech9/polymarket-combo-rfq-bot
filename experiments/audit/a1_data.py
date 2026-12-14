"""Audit checks on the development window only (20261208-20, -21)."""
import pandas as pd, numpy as np, json
N = "data/norm"
H = ["20261208-20", "20261208-21"]
T = pd.concat([pd.read_parquet(f"{N}/trades/{h}.parquet") for h in H])
R = pd.concat([pd.read_parquet(f"{N}/requests/{h}.parquet", filters=[("rfq_id", "in", list(T.rfq_id))]) for h in H])
M = pd.concat([pd.read_parquet(f"{N}/md/{h}.parquet", columns=["t_ms"]).drop_duplicates() for h in H]).t_ms.sort_values().values
print("trades", len(T), "matched requests", len(R))
T["executed_ms"] = pd.to_numeric(T.executed_ms, errors="coerce")
x = T.merge(R[["rfq_id", "recv_ms", "deadline_ms", "size", "size_unit", "direction"]], on="rfq_id", suffixes=("", "_req"))
print("exec - req recv (s):", ((x.executed_ms - x.recv_ms_req) / 1e3).describe().round(2).to_dict())
print("trade recv - exec (s):", ((x.recv_ms - x.executed_ms) / 1e3).describe().round(2).to_dict())
# md snapshot strictly between execution and trade broadcast receipt -> last look sees post-execution prices
i1 = np.searchsorted(M, x.executed_ms.values, side="right"); i2 = np.searchsorted(M, x.recv_ms.values, side="right")
print("trades with a md snapshot between executed_at and broadcast recv:", int((i2 > i1).sum()), "of", len(x))
# traded size vs requested size
b = x[x.size_unit == "notional"]; s = x[x.size_unit != "notional"]
print("BUY/notional: traded notional / requested:", (b.shares * b.price / b["size"]).describe().round(3).to_dict())
print("SELL/shares: traded shares / requested:", (s.shares / s["size"]).describe().round(3).to_dict())
print("frac trades where traded size < 0.99 requested:",
      float(((x.size_unit == "notional") & (x.shares * x.price < 0.99 * x["size"]) |
             (x.size_unit != "notional") & (x.shares < 0.99 * x["size"])).mean()))
mk = pd.read_parquet(f"{N}/markets/latest.parquet")
print("positions:", len(mk), "start null:", int(mk.start.isna().sum()))

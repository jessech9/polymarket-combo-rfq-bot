import pandas as pd, numpy as np, json, sys
tag = sys.argv[1] if len(sys.argv) > 1 else "audit_base"
Q = pd.read_parquet(f"out/quotes_{tag}.parquet"); F = pd.read_parquet(f"out/fills_{tag}.parquet")
C = pd.read_parquet(f"out/curve_{tag}.parquet"); E = pd.read_parquet(f"out/exposure_{tag}.parquet")
meta = json.load(open(f"out/meta_{tag}.json"))
print(Q.status.value_counts().to_dict())
print("replayed traded:", Q.traded_price.notna().sum(), "sampled:", Q.sampled.sum(), "both:", (Q.sampled & Q.traded_price.notna()).sum())
q = Q[Q.status != "REJECTED"]
print("quotes in replay:", len(q), "of which traded:", q.traded_price.notna().sum(), "fills:", (Q.status == "EXECUTED").sum())
print("replay accept rate (fills/quotes) ~", (Q.status == "EXECUTED").sum() / max(1, len(q)))
w = np.where(q.traded_price.notna(), 1, 1 / meta["sample"])
print("population accept rate ~", (Q.status == "EXECUTED").sum() / w.sum())
print(Q[Q.status == "REJECTED"].reason.value_counts().head(15))
print(F[["direction", "shares", "price", "fair", "max_loss", "settled", "pnl", "edge_usd", "open_at_end"]].describe().T)
print("settled:", F.settled.sum(), "open:", (~F.settled).sum())
print(C.kind.value_counts().to_dict())
print(C.tail(10))

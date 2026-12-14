"""Selection bias of 'settled' combos: a combo counts as settled as soon as ONE leg loses, but only counts as a win
when ALL legs resolved. Dev-window traded RFQs only."""
import pandas as pd
H = ["20261208-20", "20261208-21"]
T = pd.concat([pd.read_parquet(f"data/norm/trades/{h}.parquet", columns=["rfq_id", "legs", "direction", "price"]) for h in H])
mk = pd.read_parquet("data/norm/markets/latest.parquet", columns=["pos", "market", "side"])
pm = {r.pos: (r.market, r.side) for r in mk.itertuples()}
st = pd.read_parquet("data/norm/settle/latest.parquet")
S = {r.market: r.y0 for r in st.itertuples()}
c = {"lost_all_resolved": 0, "lost_some_unresolved": 0, "won": 0, "undecided": 0, "unmapped": 0}
for r in T.itertuples():
    if any(p not in pm for p in r.legs):
        c["unmapped"] += 1; continue
    res = [S.get(pm[p][0]) for p in r.legs]
    sides = [pm[p][1] for p in r.legs]
    lost = any(y is not None and y != 0.5 and ((y == 1.0) != (s == 0)) for y, s in zip(res, sides))
    unres = any(y is None for y in res)
    if lost:
        c["lost_some_unresolved" if unres else "lost_all_resolved"] += 1
    elif unres:
        c["undecided"] += 1
    else:
        c["won"] += 1
print(c)
d = c["lost_all_resolved"] + c["lost_some_unresolved"] + c["won"]
print("combo win rate among 'settled':", round(c["won"] / max(1, d), 4))
print("win rate among fully resolved only:", round(c["won"] / max(1, c["won"] + c["lost_all_resolved"]), 4))

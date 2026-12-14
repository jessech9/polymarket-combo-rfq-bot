"""Esports deep-dive (research only, bot frozen). Per esports fill of the dev replay: legs, time to start, leg moves."""
import sys, pathlib, numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from rfqbot.state import MarketState
from rfqbot.backtest import hours, settle_info, NORM
from rfqbot.bot import start_ms
state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
st = pd.read_parquet(NORM / "settle" / "latest.parquet")
S = {r.market: (r.y0, None if pd.isna(r.resolved_ms) else int(r.resolved_ms)) for r in st.itertuples()}
F = pd.read_parquet(ROOT / "out/fills_dev7.parquet"); F = F[F.sport == "esports"]
H = hours("trades"); T = pd.concat(pd.read_parquet(f, columns=["rfq_id", "legs"]) for s, f in H.items() if "20261208-20" <= s < "20261209-22")
legs = dict(zip(T.rfq_id, T.legs))
M = pd.read_parquet(ROOT / "experiments/markouts/markouts.parquet")
M = M.set_index("rfq_id")
rows = []
for r in F.itertuples():
    for p in legs[r.rfq_id]:
        mk, side = state.pos[p][0], state.pos[p][1]
        s0 = start_ms(mk); y = S.get(mk.id, (None, None))
        yy = None if y[1] is None or y[0] == 0.5 else float((y[0] == 1.0) == (side == 0))
        rows.append(dict(rfq=r.rfq_id[-6:], dir=r.direction, fair=round(r.fair, 3), price=r.price, ml=round(r.max_loss), pnl=round(r.pnl) if r.settled else None,
                         league=mk.league, family=mk.family, q=mk.question[:60], side=side,
                         min_to_start=None if s0 is None else round((s0 - r.t_ms) / 60000), y=yy))
D = pd.DataFrame(rows)
pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
print(D.to_string())
print("\nlegs by family:", D.family.value_counts().to_dict())
print("legs by league:", D.league.value_counts().to_dict())
print("min_to_start quantiles:", D.min_to_start.describe(percentiles=[.1, .25, .5]).round(0).to_dict())
mf = M.reindex(F.rfq_id)
print("\nper-fill 30m markout c/share (maker view):"); print((100 * np.where(mf.short, 1, -1) * (mf.price - mf.fair_30m)).round(2).tolist())

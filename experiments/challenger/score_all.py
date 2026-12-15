"""Score every version on every window from the replay outputs, at one settlement cutoff. Writes reports/RESULTS_ALL.md.

Settled P&L per fill: sold combo (requester bought YES) = (price - payoff) x shares; bought combo = (payoff - price) x shares,
payoff 1 if every leg won. Expected = edge at fill vs our fair. Open = fills not yet settled, valued at our fair (edge).
Trimmed = settled P&L without the 10 best and 10 worst fills. Hit rate = on combos we SOLD, mean fair vs share that hit.

Usage: python3 experiments/challenger/score_all.py [SETTLE_TABLE]
  default: data/norm/settle/latest.parquet (run python3 -m rfqbot.settle first). The write-up's numbers use the
  table saved at the 2026-12-14 06:30 UTC cutoff: data/norm/settle/cutoff_20261214-0630.parquet
"""
import sys, pathlib, time
import numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rfqbot.state import MarketState
from rfqbot.backtest import hours, settle_info, NORM

WINDOWS = {  # name: (start, end, clean-for)
    "dev":    ("20261208-20", "20261210-00", "none (all versions built on it)"),
    "v1test": ("20261210-00", "20261212-04", "v1 only (v2/v2b/v2i built after seeing it)"),
    "new":    ("20261212-04", "20261214-06", "all four (registered before it was recorded or seen)"),
}
TAGS = {  # version: tag per window
    "v1":  {"dev": "v1_dev_chk", "v1test": "rho1",       "new": "v1_ctrl"},
    "v2":  {"dev": "norep_dev",  "v1test": "v2_v1test",  "new": "v2_test"},
    "v2b": {"dev": "v2b_dev",    "v1test": "v2b_v1test", "new": "v2b_test"},
    "v2i": {"dev": "v2i_dev",    "v1test": "v2i_v1test", "new": "v2i_test"},
}

state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
SETTLE = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else NORM / "settle" / "latest.parquet"
st = pd.read_parquet(SETTLE)
S = {r.market: (r.y0, None if pd.isna(r.resolved_ms) else int(r.resolved_ms)) for r in st.itertuples()}
H = hours("trades")


def score(tag, start, end):
    F = pd.read_parquet(ROOT / "out" / f"fills_{tag}.parquet")
    T = pd.concat(pd.read_parquet(f, columns=["rfq_id", "legs"]) for s, f in H.items() if start <= s < end)
    legs = dict(zip(T.rfq_id, T.legs))
    out = []
    for r in F.itertuples():
        L = [(p, state.pos[p][0].id, state.pos[p][1], None, state.pos[p][0].game) for p in legs[r.rfq_id] if p in state.pos]
        si = settle_info(L, S)
        out.append(None if si is None else si[1])
    F["out"] = out
    done = F.out.notna()
    sgn = np.where(F.direction == "short", 1, -1)
    F["pnl"] = np.nan
    F.loc[done, "pnl"] = sgn[done] * (F.price[done] - F.out[done].astype(float)) * F.shares[done]
    s = F[done].sort_values("pnl"); o = F[~done]; sold = s[s.direction == "short"]
    return dict(fills=len(F), settled=len(s), pnl=s.pnl.sum(), exp=s.edge_usd.sum(), open_n=len(o),
                open_val=o.edge_usd.sum(), trimmed=s.pnl.iloc[10:-10].sum(), worst10=s.pnl.iloc[:10].sum(),
                sold=len(sold), priced=sold.fair.mean(), hit=(sold.out == 1).mean())


rows = []
for w, (a, b, clean) in WINDOWS.items():
    for v, tags in TAGS.items():
        rows.append(dict(window=w, version=v, **score(tags[w], a, b)))
R = pd.DataFrame(rows)
fmt = lambda x: f"{x:,.0f}"
lines = [f"# All versions, all windows (settlement table {SETTLE.name}, scored {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())})", ""]
for w, (a, b, clean) in WINDOWS.items():
    lines += [f"## {w}: {a} to {b} UTC. Clean for: {clean}", "",
              "| version | fills | settled | settled P&L | expected | open (at fair) | total | without 10 best/worst | sold: priced hit | sold: actual hit |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in R[R.window == w].itertuples():
        lines.append(f"| {r.version} | {r.fills} | {r.settled} | {fmt(r.pnl)} | {fmt(r.exp)} | {r.open_n} ({fmt(r.open_val)}) | "
                     f"{fmt(r.pnl + r.open_val)} | {fmt(r.trimmed)} | {r.priced:.1%} | {r.hit:.1%} |")
    lines.append("")
(ROOT / "reports" / "RESULTS_ALL.md").write_text("\n".join(lines))
print("\n".join(lines))

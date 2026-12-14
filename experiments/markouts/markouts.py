"""Markouts on every executed RFQ (whoever filled it), and whether requester identity predicts them.

    python3 experiments/markouts/markouts.py --start 20261208-20 --end 20261210-00

For each RFQ_TRADE in the window:
  fair0      = combo fair at execution time, from the frozen pricer (leg snapshots strictly before execution)
  fair_h     = the same combo re-priced h = 1, 5, 30 minutes later (same legs, later snapshots)
  payoff     = 1 / 0 if every leg has resolved (void combos dropped)
Maker markout per share (the maker is short YES when the requester BUYs):
  short: price - fair_h          long: fair_h - price
expressed in cents per share (c_*) and standardized by the payoff sd sqrt(fair0 (1 - fair0)) (mo_*), so combos at
different price levels are comparable without dividing by a fair that can be 0.0001. markout at h=0 is the edge
the maker charged; the drop from h=0 to h=30m (or to settlement) is adverse selection.

Requester toxicity: each requester's mean 30-minute markout (as a fraction of fair), shrunk toward the overall mean
with a normal-normal empirical Bayes model (between-requester variance tau^2 by method of moments). The test of
whether it is worth using: estimate on the first half of the window, check whether it ranks requesters' markouts in
the second half (held out). Only legs priced by the frozen pricer are used, so in-play legs are included here
(the bot refuses them, but they are where informed flow would show up).
"""
import argparse, glob, json, pathlib, sys
import numpy as np, pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rfqbot.state import MarketState
from rfqbot.corr import CorrTable
from rfqbot.pricing import fair_value
from rfqbot.bot import start_ms, sport_of
from rfqbot.backtest import hours, settle_info, NORM

HORIZONS = {"1m": 60_000, "5m": 300_000, "30m": 1_800_000}
OUT = pathlib.Path(__file__).resolve().parent


def price(state, table, pos_ids, t):
    legs = []
    for p in pos_ids:
        L = state.leg(p, t)
        if isinstance(L, str):
            return None, None
        legs.append(L)
    f = fair_value(legs, table)
    return (None if f.reject else f.fair), legs


def collect(start, end):
    table = CorrTable(json.loads((ROOT / "data" / "corr_table.json").read_text()))
    state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
    st = pd.read_parquet(NORM / "settle" / "latest.parquet")
    S = {r.market: (r.y0, None if pd.isna(r.resolved_ms) else int(r.resolved_ms)) for r in st.itertuples()}
    H_tr, H_md = hours("trades"), hours("md")
    stems = [s for s in sorted(set(H_tr) & set(H_md)) if start <= s < end]
    rows, due, leg_out = [], [], []                     # due: (t_due, row index, horizon)
    for stem in stems:
        T = pd.read_parquet(H_tr[stem])
        M = pd.read_parquet(H_md[stem])
        ev = [(int(t), 0, g) for t, g in M.groupby("t_ms")]
        ev += [(int(r.executed_ms or r.recv_ms), 1, r) for r in T.itertuples(index=False)]
        ev.sort(key=lambda x: (x[0], x[1]))
        for t, kind, x in ev:
            if kind == 0:
                state.apply_snapshot(t, x.token.values, x.mid.values, x.spread.values)
                keep = []
                for d in due:
                    if d[0] <= t:          # first snapshot at or after t_exec + h
                        r = rows[d[1]]
                        f, _ = price(state, table, r["legs"], t)
                        r["fair_" + d[2]] = f
                    else:
                        keep.append(d)
                due = keep
                continue
            if x.side != "YES":
                continue
            f0, legs = price(state, table, list(x.legs), t)
            if f0 is None:
                continue
            short = x.direction == "BUY"
            leg_rows = [(L.pos, L.mk.id, L.side, L.p, L.mk.game) for L in legs]
            si = settle_info(leg_rows, S)
            starts = [start_ms(L.mk) for L in legs]
            sports = {sport_of(L.mk) for L in legs}
            r = {"rfq_id": x.rfq_id, "t_ms": t, "requester": x.requester, "short": short, "price": x.price,
                 "shares": x.shares, "n_legs": len(legs), "fair0": f0, "legs": list(x.legs),
                 "inplay": any(s is not None and s <= t for s in starts),
                 "sport": sports.pop() if len(sports) == 1 else "mixed",
                 "payoff": (None if si is None or si[1] is None else float(si[1])),
                 # every leg resolved: an outcome sample free of the "losses settle first" selection
                 "all_resolved": all(S.get(L.mk.id, (None, None))[1] is not None for L in legs),
                 "games": "|".join(sorted({L.mk.game for L in legs})),
                 "same_game": len({L.mk.game for L in legs}) < len({L.mk.id for L in legs}),
                 "indep": float(np.prod([L.p for L in legs]))}
            rows.append(r)
            for L in legs:                  # leg-level view: which legs requesters pick and how they resolve
                yr = S.get(L.mk.id)
                y = None if yr is None or yr[1] is None or yr[0] == 0.5 else float((yr[0] == 1.0) == (L.side == 0))
                leg_out.append({"rfq_id": x.rfq_id, "t_ms": t, "market": L.mk.id, "family": L.mk.family,
                                "league": L.mk.league, "game": L.mk.game, "side": L.side, "p": L.p,
                                "spread": L.spread, "short": short, "inplay": r["inplay"], "y": y})
            for h, ms in HORIZONS.items():
                due.append((t + ms, len(rows) - 1, h))
        print(stem, len(rows), flush=True)
    pd.DataFrame(leg_out).to_parquet(OUT / "markout_legs.parquet", index=False)
    D = pd.DataFrame(rows).drop(columns="legs")
    sgn = np.where(D.short, 1.0, -1.0)
    sd = np.sqrt(D.fair0 * (1 - D.fair0))          # sd of the combo payoff: makes markouts comparable across levels
    D["c_0"] = 100 * sgn * (D.price - D.fair0)
    D["mo_0"] = sgn * (D.price - D.fair0) / sd
    for h in HORIZONS:
        D["c_" + h] = 100 * sgn * (D.price - D["fair_" + h])
        D["mo_" + h] = sgn * (D.price - D["fair_" + h]) / sd
    D["c_settle"] = 100 * sgn * (D.price - D.payoff)
    D["mo_settle"] = sgn * (D.price - D.payoff) / sd
    D["usd_0"] = sgn * (D.price - D.fair0) * D.shares
    D["usd_settle"] = sgn * (D.price - D.payoff) * D.shares
    return D


def eb_shrink(g, col):
    """Normal-normal empirical Bayes: per-requester posterior mean of col."""
    s = g.groupby("requester")[col].agg(["mean", "count", "var"])
    mu = g[col].mean()
    sig2 = g.groupby("requester")[col].var().dropna()
    sig2 = float(np.average(sig2, weights=s.loc[sig2.index, "count"] - 1)) if len(sig2) else float(g[col].var())
    # method of moments: Var(requester means) = tau^2 + E[sig2 / n]
    tau2 = max(0.0, float(s["mean"].var() - np.mean(sig2 / s["count"])))
    k = tau2 / (tau2 + sig2 / s["count"])
    s["post"] = mu + k * (s["mean"] - mu)
    s["k"] = k
    return s, mu, tau2, sig2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20261208-20")
    ap.add_argument("--end", default="20261210-00")
    a = ap.parse_args()
    D = collect(a.start, a.end)
    D.to_parquet(OUT / "markouts.parquet", index=False)
    L = []
    cols = ["c_0", "c_1m", "c_5m", "c_30m", "c_settle"]
    L.append(f"# Markouts on executed RFQs ({a.start} to {a.end} UTC)\n")
    L.append(f"{len(D)} executed RFQs priced by the frozen pricer; {D.payoff.notna().sum()} settled. Maker markout "
             "in cents per share (positive = the maker gained); mean [median]. Settlement: mean over settled trades, "
             "with its standard error.\n")
    L.append("| group | n | at fill | +1m | +5m | +30m | settlement (mean) |\n|---|---|---|---|---|---|---|")

    def line(name, g):
        m = [f"{g[c].mean():+.2f} [{g[c].median():+.2f}]" if c != "c_settle" else
             f"{g[c].mean():+.2f} +/- {g[c].std() / max(1, g[c].notna().sum()) ** .5:.2f} (n={g[c].notna().sum()})"
             for c in cols]
        L.append(f"| {name} | {len(g)} | " + " | ".join(m) + " |")
    line("all", D)
    for k, g in D.groupby("inplay"):
        line("in play" if k else "pre-game", g)
    for k, g in D[~D.inplay].groupby("sport"):
        if len(g) >= 30:
            line(f"pre-game {k}", g)
    for k, g in D[~D.inplay].groupby(pd.cut(D.n_legs, [0, 2, 3, 5, 99], labels=["2", "3", "4-5", "6+"]), observed=True):
        line(f"pre-game {k} legs", g)
    # requester persistence: first half -> second half (pre-game only, the flow the bot quotes)
    P = D[~D.inplay & D.mo_30m.notna()].copy()
    mid = P.t_ms.median()
    A, B = P[P.t_ms < mid], P[P.t_ms >= mid]
    s, mu, tau2, sig2 = eb_shrink(A, "mo_30m")
    Bm = B.groupby("requester").mo_30m.agg(["mean", "count"])
    J = s.join(Bm, rsuffix="_test", how="inner")
    L.append(f"\n## Requester toxicity (pre-game, standardized 30-minute markout)\n")
    L.append(f"First half: {len(A)} trades from {A.requester.nunique()} requesters; overall mean {mu:+.4f}, "
             f"between-requester sd {tau2 ** .5:.4f}, within-requester sd {sig2 ** .5:.4f}. "
             f"Median shrinkage weight on a requester's own mean: {s.k.median():.2f}.")
    if len(J) >= 5:
        c = np.corrcoef(J["post"], J["mean_test"])[0, 1]
        cw = np.average((J["post"] - J["post"].mean()) * (J["mean_test"] - J["mean_test"].mean()),
                        weights=J["count_test"])
        L.append(f"Requesters seen in both halves: {len(J)} ({int(J.count_test.sum())} second-half trades). "
                 f"Correlation of first-half posterior with second-half mean markout: {c:+.2f} "
                 f"(trade-weighted covariance {cw:+.2e}).")
        # what a requester-based charge would have done: second-half markout by first-half tercile
        J["tercile"] = pd.qcut(J["post"].rank(method="first"), 3, labels=["least toxic", "middle", "most toxic"])
        Bt = B.merge(J[["tercile"]], left_on="requester", right_index=True)
        L.append("\n| first-half posterior tercile | second-half trades | second-half mean 30m markout |\n|---|---|---|")
        for k, g in Bt.groupby("tercile", observed=True):
            L.append(f"| {k} | {len(g)} | {g.mo_30m.mean():+.4f} |")
        new = B[~B.requester.isin(A.requester)]
        L.append(f"| not seen in first half | {len(new)} | {new.mo_30m.mean():+.4f} |")
    top = D.groupby("requester").agg(n=("rfq_id", "size"), mo0=("c_0", "mean"), mo30=("c_30m", "mean"),
                                     inplay=("inplay", "mean"), usd=("usd_0", "sum")).sort_values("n").tail(10)
    L.append("\n## Busiest requesters (whole window)\n")
    L.append("| requester | trades | mean edge at fill (c) | mean 30m markout (c) | share in play |\n|---|---|---|---|---|")
    for k, r in top[::-1].iterrows():
        L.append(f"| {k[:12]}... | {int(r.n)} | {r.mo0:+.2f} | {r.mo30:+.2f} | {r.inplay:.0%} |")
    (OUT / "REPORT.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()

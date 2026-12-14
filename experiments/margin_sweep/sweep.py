"""Fill rate vs profit as a function of our margin, from the winning prices of executed RFQs (no replay needed).

    python3 experiments/margin_sweep/sweep.py      # needs experiments/markouts/markouts.parquet

For every pre-game executed RFQ (the flow the bot quotes), the winner charged a relative margin
    r_w = (price - fair0) / fair0      (requester BUY; sign flipped for SELL)
over our frozen fair. A flat policy "quote fair x (1 + r)" wins exactly the RFQs with r <= r_w, at its own price.
Its profit on those, per horizon h, is shares x (fair0 x (1 + r) - fair_h) (short; flipped for long): the edge
charged minus the later move of the fair. Shares are capped at a max loss of $500 per fill (the bot's 1% combo limit
at $50k equity) so a few huge tickets do not dominate. Settlement P&L uses only fills with every leg resolved.
This ignores the risk book, the itemized adjustments and last look: it maps the trade-off, it does not replace the
replay. Uncertainty: 90% intervals from resampling games (each fill is assigned to its first game).
"""
import pathlib
import numpy as np, pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
D = pd.read_parquet(HERE.parent / "markouts" / "markouts.parquet")
D = D[~D.inplay & D.fair_30m.notna()].copy()
sgn = np.where(D.short, 1.0, -1.0)
D["r_w"] = sgn * (D.price - D.fair0) / D.fair0
ml_ps = np.where(D.short, 1 - D.fair0, D.fair0)
D["sh"] = np.minimum(D.shares, 500 / ml_ps)
D["g1"] = D.games.str.split("|").str[0]
D["res"] = D.all_resolved & D.payoff.notna()
rng = np.random.default_rng(0)
gs = D.g1.unique()
idx = {k: v.index.values for k, v in D.groupby("g1")}
boots = [np.concatenate([idx[k] for k in rng.choice(gs, len(gs))]) for _ in range(300)]


def stats(r, sub):
    win = sub.r_w >= r - 1e-12
    W = sub[win]
    s = np.where(W.short, 1.0, -1.0)
    px = W.fair0 * (1 + s * r)
    e0 = (s * (px - W.fair0) * W.sh).sum()
    e30 = (s * (px - W.fair_30m) * W.sh).sum()
    R = W[W.res]
    s2 = np.where(R.short, 1.0, -1.0)
    es = (s2 * (R.fair0 * (1 + s2 * r) - R.payoff) * R.sh).sum()
    return win.mean(), len(W), e0, e30, es, len(R)


rows = []
for r in [0.0, 0.005, 0.01, 0.015, 0.02, 0.03, 0.04, 0.06, 0.08, 0.10]:
    fr, n, e0, e30, es, nr = stats(r, D)
    bs = [stats(r, D.loc[b])[3] for b in boots]
    lo, hi = np.percentile(bs, [5, 95])
    rows.append((r, fr, n, e0, e30, lo, hi, es, nr))
L = ["# Margin sweep: fill rate vs profit (pre-game executed RFQs, dev window)\n",
     f"{len(D)} pre-game executed RFQs with a 30-minute re-price; {D.res.sum()} with every leg resolved. "
     f"Winner's margin over our fair: median {D.r_w.median():+.3f}, quartiles {D.r_w.quantile(.25):+.3f} / "
     f"{D.r_w.quantile(.75):+.3f}.\n",
     "| our margin (x fair) | share of trades won | fills | edge at fill $ | P&L after 30 min $ [90% CI] | settlement P&L $ (fills with all legs resolved) |",
     "|---|---|---|---|---|---|"]
for r, fr, n, e0, e30, lo, hi, es, nr in rows:
    L.append(f"| {r:.3f} | {fr:.1%} | {n} | {e0:+.0f} | {e30:+.0f} [{lo:+.0f}, {hi:+.0f}] | {es:+.0f} (n={nr}) |")
# where does the 30-minute loss sit? by the winner's margin
D["rw_bin"] = pd.cut(D.r_w, [-1, 0, 0.01, 0.02, 0.04, 0.08, 10])
D["mo30"] = sgn * (D.fair0 - D.fair_30m) * D.sh          # fair move against the maker, $ (excl. edge)
L.append("\n| winner's margin | trades | mean fair move against the maker after 30 min, cents/share | $ |\n|---|---|---|---|")
for k, g in D.groupby("rw_bin", observed=True):
    L.append(f"| {k} | {len(g)} | {100 * (np.where(g.short, 1, -1) * (g.fair0 - g.fair_30m)).mean():+.2f} | {g.mo30.sum():+.0f} |")
(HERE / "REPORT.md").write_text("\n".join(L) + "\n")
print("\n".join(L))

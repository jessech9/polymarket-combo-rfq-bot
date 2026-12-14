"""Estimate same-game leg correlations from resolved games.

    python3 -m rfqbot.fitcorr          (needs data/hist/pregame.csv from rfqbot/corrdata.py)
    -> data/corr_table.json, reports/corr_fit.md

Method
- Every pair of markets in the same game gives one observation: pre-game prices (p1, p2) and outcomes (y1, y2).
  The pair is classified exactly as the live pricer would (rfqbot/corr.py classify, outcome-0 sides), which gives a
  class and an orientation sign s.
- For a class, the Gaussian copula with correlation rho gives the four cell probabilities:
      P11 = Phi2(z1, z2; s*rho), P10 = p1 - P11, P01 = p2 - P11, P00 = 1 - p1 - p2 + P11
  and rho is chosen to maximize the log-likelihood of the observed cells (grid search, then refine).
  The market prices are taken as the marginals, so rho only measures dependence beyond what the prices imply.
- Uncertainty: cluster bootstrap over games (games resampled with replacement, 200 draws); se = bootstrap std.
- Check on the independence assumption across games: the same fit on pairs from *different* games of the same league
  and day ("cross_game") should give rho near 0.
- Pairs with a pre-game price outside [0.03, 0.97] are dropped (nearly decided, carry little information).
"""
import itertools, json, pathlib, random
import numpy as np, pandas as pd
from scipy.special import ndtri
from rfqbot.corr import classify, bvn_cdf
from rfqbot.legs import Market

ROOT = pathlib.Path(__file__).resolve().parent.parent
SEED = 20261208


def to_market(r):
    nz = lambda v: None if pd.isna(v) else v
    return Market(id=str(r.market), question=r.question, family=r.family, game=r.game, league=r.league, teams=(),
                  team=None if pd.isna(r.team) else int(r.team), is_draw=bool(r.is_draw), over=bool(r.over),
                  player=nz(r.player), stat=nz(r.stat), line=nz(r.line), negrisk=nz(r.negrisk), score=None,
                  sport_det=False)


def loglik(rho, z1, z2, p1, p2, y1, y2, s):
    p11 = bvn_cdf(z1, z2, s * rho)
    p11 = np.clip(p11, 1e-12, None)
    cells = np.where(y1 & y2, p11, np.where(y1 & ~y2, p1 - p11, np.where(~y1 & y2, p2 - p11, 1 - p1 - p2 + p11)))
    return float(np.sum(np.log(np.clip(cells, 1e-12, None))))


def fit(d):
    args = (d.z1.values, d.z2.values, d.p1.values, d.p2.values, d.y1.values.astype(bool), d.y2.values.astype(bool),
            d.s.values)
    grid = np.linspace(-0.95, 0.95, 39)
    ll = [loglik(r, *args) for r in grid]
    r0 = grid[int(np.argmax(ll))]
    fine = np.linspace(max(-0.97, r0 - 0.05), min(0.97, r0 + 0.05), 21)
    llf = [loglik(r, *args) for r in fine]
    return float(fine[int(np.argmax(llf))]), max(llf) - loglik(0.0, *args)


def recording_start():
    """Start of the RFQ recording (first raw hour). Games that started later are excluded from the fit, so the
    correlation table contains no information from inside the backtest period."""
    import glob
    fs = sorted(glob.glob(str(ROOT / "data" / "raw" / "2*.jsonl.gz")))
    stem = pathlib.Path(fs[0]).name.split(".")[0] if fs else None
    # fixed fallback: the recording began 2026-12-08 20:00 UTC (raw files live on an external SSD that may be unplugged)
    return pd.Timestamp(f"{stem[:8]}T{stem[9:11]}:00:00Z") if stem else pd.Timestamp("2026-12-08T20:00:00Z")


def main():
    H = pd.read_csv(ROOT / "data" / "hist" / "pregame.csv")
    cut = recording_start()
    start = pd.to_datetime(H.start.str.replace(" ", "T").str.replace(r"\+00$", "+00:00", regex=True), utc=True,
                           errors="coerce")
    n0 = H.game.nunique()
    H = H[start < cut]
    print(f"games starting before the recording ({cut}): {H.game.nunique()} of {n0}", flush=True)
    H = H[(H.p > 0.03) & (H.p < 0.97)].copy()
    rows = []
    for g, d in H.groupby("game"):
        recs = list(d.itertuples())
        for a, b in itertools.combinations(recs, 2):
            if not pd.isna(a.negrisk) and a.negrisk == b.negrisk:
                continue                                    # mutually exclusive: exact, not estimated
            cls, s = classify((to_market(a), 0), (to_market(b), 0), a.p, b.p)
            if cls in (None, "nested", "unoriented", "duplicate", "contradiction"):
                continue
            rows.append((g, cls, s, a.p, b.p, a.y, b.y))
    # cross-game control: pairs of moneyline/total legs from different games, same league and day
    rnd = random.Random(SEED)
    H["day"] = H.game.str[-10:]
    for (lg, day), d in H[H.family.isin(["moneyline", "totals"])].groupby(["league", "day"]):
        games = d.game.unique()
        if len(games) < 2:
            continue
        recs = list(d.itertuples())
        for _ in range(min(60, len(recs) * 2)):
            a, b = rnd.sample(recs, 2)
            if a.game != b.game:
                rows.append((f"{a.game}|{b.game}", "cross_game", 1, a.p, b.p, a.y, b.y))
    P = pd.DataFrame(rows, columns=["game", "cls", "s", "p1", "p2", "y1", "y2"])
    P["z1"], P["z2"] = ndtri(P.p1), ndtri(P.p2)
    table, lines = {}, []
    rng = np.random.default_rng(SEED)
    for cls, d in P.groupby("cls"):
        games = d.game.unique()
        if len(games) < 10:
            continue
        rho, dll = fit(d)
        by = {g: x for g, x in d.groupby("game")}
        boots = []
        for _ in range(200):
            pick = rng.choice(games, len(games))
            boots.append(fit(pd.concat([by[g] for g in pick]))[0])
        se = float(np.std(boots))
        table[cls] = {"rho": round(rho, 3), "se": round(se, 3), "n_pairs": int(len(d)), "n_games": int(len(games)),
                      "ll_gain_vs_indep": round(dll, 2)}
        lines.append(f"| {cls} | {rho:+.2f} | {se:.2f} | [{np.percentile(boots, 5):+.2f}, {np.percentile(boots, 95):+.2f}] "
                     f"| {len(d):,} | {len(games):,} | {dll:.1f} |")
        print(cls, table[cls], flush=True)
    (ROOT / "data" / "corr_table.json").write_text(json.dumps(table, indent=1))
    rep = ROOT / "reports"
    rep.mkdir(exist_ok=True)
    (rep / "corr_fit.md").write_text(
        "# Same-game correlation fit\n\nGaussian-copula rho per pair class, maximum likelihood on resolved games "
        f"(pre-game prices, outcomes). {H.game.nunique():,} games that started before the RFQ recording began "
        f"({cut:%Y-%m-%d %H:%M} UTC), {len(H):,} markets. 90% interval from a cluster "
        "bootstrap over games (200 draws). `ll gain` = log-likelihood improvement over rho = 0.\n\n"
        "| class | rho | se | 90% interval | pairs | games | ll gain |\n|---|---|---|---|---|---|---|\n"
        + "\n".join(lines) + "\n\n`cross_game` is a control (pairs from different games, same league and day): it "
        "should be near 0, which supports pricing legs from different games as independent.\n")


if __name__ == "__main__":
    main()

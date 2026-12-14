"""Compare dependence models on held-out history (before any backtest data).

    python3 -m rfqbot.validate_corr      -> reports/corr_validation.md, data/corr_table_sport.json

Data: the same resolved games as rfqbot/fitcorr.py (pre-game prices, outcomes), only games that started before the RFQ
recording. Split in time: games in the last 7 days before the recording are the TEST set; everything earlier is TRAIN.

Models (each gives a copula rho for every same-game pair, then the probability of the observed outcome cell):
  independent   rho = 0
  pooled        one rho per pair class, fitted on TRAIN (the frozen production method)
  by sport      one rho per (pair class, sport), fitted on TRAIN; falls back to pooled if < 30 TRAIN games
  goals         soccer full-time pairs: game-specific rho from a Poisson goals model fitted to that game's own pre-game
                prices (no outcomes used, nothing fitted on TRAIN); all other pairs: pooled
Score: mean log-likelihood per pair on TEST (higher is better), and the difference vs pooled with a 90% interval from
a bootstrap over TEST games (pairs inside a game are not independent, so games are resampled, not pairs).
"""
import itertools, json, pathlib
import numpy as np, pandas as pd
from scipy.special import ndtri
from rfqbot.corr import classify, bvn_cdf
from rfqbot.fitcorr import to_market, fit, recording_start, SEED
from rfqbot.legs import SOCCER_LEAGUES
from rfqbot.bot import SPORT
from rfqbot import goals

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEST_DAYS = 7
SKIP = (None, "nested", "unoriented", "duplicate", "contradiction")


def sport_of_game(d):
    lg = d.league.iloc[0]
    if d.is_draw.any() or d.family.str.startswith("soccer").any() or lg in SOCCER_LEAGUES:
        return "soccer"
    return SPORT.get(lg, "other")


def cell_ll(r, p1, p2, y1, y2):
    z1, z2 = ndtri(p1), ndtri(p2)
    p11 = np.clip(bvn_cdf(z1, z2, r), 1e-12, None)
    c = np.where(y1 & y2, p11, np.where(y1 & ~y2, p1 - p11, np.where(~y1 & y2, p2 - p11, 1 - p1 - p2 + p11)))
    return np.log(np.clip(c, 1e-12, None))


def main():
    H0 = pd.read_csv(ROOT / "data" / "hist" / "pregame.csv", low_memory=False)
    cut = recording_start()
    H0["t"] = pd.to_datetime(H0.start.str.replace(" ", "T").str.replace(r"\+00$", "+00:00", regex=True), utc=True,
                             errors="coerce")
    H0 = H0[H0.t < cut]
    split = cut - pd.Timedelta(days=TEST_DAYS)
    rows, lam = [], {}
    for g, d0 in H0.groupby("game"):
        sport = sport_of_game(d0)
        if sport == "soccer":       # goals model: fit (l1, l2) to every full-time market price of this game
            anchors = []
            for r in d0.itertuples():
                if 0.02 < r.p < 0.98:
                    e = goals.event(to_market(r))
                    if e is not None:
                        anchors.append((e, r.p))
            lam[g] = goals.fit_lambdas(anchors) if len(anchors) >= 2 else None
        d = d0[(d0.p > 0.03) & (d0.p < 0.97)]
        test = bool(d0.t.min() >= split)
        recs = list(d.itertuples())
        for a, b in itertools.combinations(recs, 2):
            if not pd.isna(a.negrisk) and a.negrisk == b.negrisk:
                continue
            ma, mb = to_market(a), to_market(b)
            cls, s = classify((ma, 0), (mb, 0), a.p, b.p)
            if cls in SKIP:
                continue
            rg = None
            if sport == "soccer" and lam.get(g):
                ea, eb = goals.event(ma), goals.event(mb)
                if ea is not None and eb is not None:
                    rg = goals.implied_rho(ea, eb, goals.score_dist(*lam[g]))
            rows.append((g, test, sport, cls, s, a.p, b.p, bool(a.y), bool(b.y), rg))
    P = pd.DataFrame(rows, columns=["game", "test", "sport", "cls", "s", "p1", "p2", "y1", "y2", "rho_goals"])
    P["z1"], P["z2"] = ndtri(P.p1), ndtri(P.p2)
    TR, TE = P[~P.test], P[P.test].copy()
    print(f"train: {TR.game.nunique():,} games, {len(TR):,} pairs; test: {TE.game.nunique():,} games, {len(TE):,} pairs",
          flush=True)
    # pooled and by-sport fits on TRAIN
    pooled, bysport = {}, {}
    for cls, d in TR.groupby("cls"):
        if d.game.nunique() >= 30:
            pooled[cls] = fit(d)[0]
    for (cls, sp), d in TR.groupby(["cls", "sport"]):
        if d.game.nunique() >= 30:
            bysport[f"{cls}|{sp}"] = {"rho": round(fit(d)[0], 3), "n_games": int(d.game.nunique())}
    TE["r_pooled"] = [s * pooled.get(c, 0.0) for c, s in zip(TE.cls, TE.s)]
    TE["r_sport"] = [s * bysport.get(f"{c}|{sp}", {"rho": pooled.get(c, 0.0)})["rho"]
                     for c, s, sp in zip(TE.cls, TE.s, TE.sport)]
    TE["r_goals"] = np.where(TE.rho_goals.notna(), TE.rho_goals, TE.r_pooled)
    y1, y2 = TE.y1.values, TE.y2.values
    for m in ("indep", "pooled", "sport", "goals"):
        r = 0.0 if m == "indep" else TE[f"r_{m}"].values
        TE[f"ll_{m}"] = cell_ll(r, TE.p1.values, TE.p2.values, y1, y2)
    TE["goals_pair"] = TE.rho_goals.notna()

    rng = np.random.default_rng(SEED)

    def compare(d, a, b="pooled"):
        """mean ll per pair of model a minus model b, with a game-bootstrap 90% interval"""
        g = d.groupby("game").agg(n=("ll_pooled", "size"), da=(f"ll_{a}", "sum"), db=(f"ll_{b}", "sum"))
        diff = (g.da - g.db).values; n = g.n.values
        est = diff.sum() / n.sum()
        bs = []
        for _ in range(1000):
            i = rng.integers(0, len(g), len(g))
            bs.append(diff[i].sum() / n[i].sum())
        return est, np.percentile(bs, 5), np.percentile(bs, 95)

    out = ["# Dependence models on held-out games\n",
           f"Resolved games before the RFQ recording ({cut:%Y-%m-%d %H:%M} UTC). TRAIN: games before "
           f"{split:%Y-%m-%d} ({TR.game.nunique():,} games, {len(TR):,} pairs). TEST: the last {TEST_DAYS} days "
           f"({TE.game.nunique():,} games, {len(TE):,} pairs). Score = mean log-likelihood per same-game pair of the "
           "observed outcome (both won / only one / neither) given the pre-game prices; higher is better. 'vs pooled' "
           "= difference from the frozen production method, x1000, with a 90% interval from resampling TEST games.\n"]
    subsets = [("all same-game pairs", TE), ("soccer pairs the goals model covers", TE[TE.goals_pair]),
               ("soccer, other pairs", TE[(TE.sport == "soccer") & ~TE.goals_pair])]
    for sp in ("basketball", "hockey", "football", "tennis", "esports"):
        if (TE.sport == sp).sum() > 200:
            subsets.append((sp, TE[TE.sport == sp]))
    out.append("| pairs | n pairs | games | independent | pooled (frozen) | by sport | goals |\n|---|---|---|---|---|---|---|")
    for nm, d in subsets:
        if not len(d):
            continue
        cells = []
        for m in ("indep", "pooled", "sport", "goals"):
            if m == "pooled":
                cells.append(f"{d.ll_pooled.mean():.4f}")
            else:
                e, lo, hi = compare(d, m)
                cells.append(f"{d[f'll_{m}'].mean():.4f} ({1000 * e:+.1f} [{1000 * lo:+.1f}, {1000 * hi:+.1f}])")
        out.append(f"| {nm} | {len(d):,} | {d.game.nunique():,} | " + " | ".join(cells) + " |")
    # where the goals model differs most: by class
    g = TE[TE.goals_pair]
    if len(g):
        out.append("\nGoals model vs pooled on soccer pairs, by pair class (TEST): the goals model's rho varies by game; "
                   "shown are its average and spread across pairs, next to the single pooled value.\n")
        out.append("| class | pairs | pooled rho | goals rho mean | goals rho 10-90% | ll diff x1000 [90%] |\n|---|---|---|---|---|---|")
        for cls, d in g.groupby("cls"):
            if len(d) < 100:
                continue
            e, lo, hi = compare(d, "goals")
            rr = d.rho_goals * d.s       # back to the class orientation for comparison
            out.append(f"| {cls} | {len(d):,} | {pooled.get(cls, 0):+.2f} | {rr.mean():+.2f} | "
                       f"[{rr.quantile(.1):+.2f}, {rr.quantile(.9):+.2f}] | {1000 * e:+.1f} [{1000 * lo:+.1f}, {1000 * hi:+.1f}] |")
    rep = ROOT / "reports"; rep.mkdir(exist_ok=True)
    (rep / "corr_validation.md").write_text("\n".join(out) + "\n")
    (ROOT / "data" / "corr_table_sport.json").write_text(json.dumps({"pooled_train": pooled, "by_sport": bysport}, indent=1))
    print("\n".join(out))


if __name__ == "__main__":
    main()

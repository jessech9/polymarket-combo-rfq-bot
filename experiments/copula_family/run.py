"""Copula family comparison for same-game pairs (Gaussian vs Student-t vs Archimedean), time-blocked CV.

    cd totalis-takehome && nice -n 15 python3 experiments/copula_family/run.py
    -> experiments/copula_family/{pairs.parquet, results.json, REPORT_tables.md}

Data: data/hist/pregame_frozen.csv only, games with start < 2026-12-08 20:00 UTC. Pairs built exactly as
rfqbot/fitcorr.py. For a pair, the copula enters only through P11 = C(p1, p2; s*a); P10 = p1 - P11, P01 = p2 - P11,
P00 = 1 - p1 - p2 + P11.
"""
import itertools, json, pathlib, sys, time
import numpy as np, pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(HERE))
from rfqbot.corr import classify                                  # noqa: E402
from rfqbot.fitcorr import to_market, SEED                         # noqa: E402
from rfqbot.validate_corr import sport_of_game                     # noqa: E402
from copulas import p11, verify                                    # noqa: E402

CUT = pd.Timestamp("2026-12-08T20:00:00Z")
SKIP = (None, "nested", "unoriented", "duplicate", "contradiction")
NFOLD = 5
MIN_GAMES = 30            # classes with fewer training games get a = 0 (independence) in every family
MAX_FIT = 20_000          # subsample of training pairs per class for fitting
DF_GRID = [2, 3, 4, 5, 7, 10, 15, 20, 30, 50]
FIXED = ["gauss", "t3", "t5", "t10", "t30", "frank", "clayton", "sclayton"]
TFAM = [f"t{d}" for d in DF_GRID]
NBOOT = 1000


def build_pairs():
    f = HERE / "pairs.parquet"
    if f.exists():
        return pd.read_parquet(f)
    H0 = pd.read_csv(ROOT / "data" / "hist" / "pregame_frozen.csv", low_memory=False)
    H0["t"] = pd.to_datetime(H0.start.str.replace(" ", "T").str.replace(r"\+00$", "+00:00", regex=True), utc=True,
                             errors="coerce")
    H0 = H0[H0.t < CUT]
    rows = []
    for g, d0 in H0.groupby("game"):
        sport = sport_of_game(d0)
        t0 = d0.t.min()
        d = d0[(d0.p > 0.03) & (d0.p < 0.97)]
        recs = list(d.itertuples())
        for a, b in itertools.combinations(recs, 2):
            if not pd.isna(a.negrisk) and a.negrisk == b.negrisk:
                continue
            cls, s = classify((to_market(a), 0), (to_market(b), 0), a.p, b.p)
            if cls in SKIP:
                continue
            rows.append((g, t0, sport, cls, s, a.p, b.p, bool(a.y), bool(b.y)))
    P = pd.DataFrame(rows, columns=["game", "t", "sport", "cls", "s", "p1", "p2", "y1", "y2"])
    P.to_parquet(f)
    return P


def cell_ll(fam, a, p1, p2, y1, y2):
    q = p11(fam, p1, p2, a)
    c = np.where(y1 & y2, q, np.where(y1 & ~y2, p1 - q, np.where(~y1 & y2, p2 - q, 1 - p1 - p2 + q)))
    return np.log(np.clip(c, 1e-12, None))


def fit_param(fam, d):
    """ML for the class parameter (rho for gauss/t, Kendall tau for Archimedean): grid, then refine."""
    args = (d.p1.values, d.p2.values, d.y1.values, d.y2.values)
    s = d.s.values
    lo, hi = (-0.95, 0.95)
    grid = np.linspace(lo, hi, 39)
    ll = [cell_ll(fam, s * r, *args).sum() for r in grid]
    r0 = grid[int(np.argmax(ll))]
    fine = np.linspace(max(-0.97, r0 - 0.05), min(0.97, r0 + 0.05), 21)
    llf = [cell_ll(fam, s * r, *args).sum() for r in fine]
    return float(fine[int(np.argmax(llf))])


def fit_all(fam, TR, rng):
    par = {}
    for cls, d in TR.groupby("cls"):
        if d.game.nunique() < MIN_GAMES:
            continue
        if len(d) > MAX_FIT:
            d = d.iloc[rng.choice(len(d), MAX_FIT, replace=False)]
        par[cls] = fit_param(fam, d)
    return par


def score(fam, par, D):
    """held-out ll per pair; NaN for classes not fitted (< MIN_GAMES training games), so they are left out of every
    comparison (a t copula at rho = 0 is not independence, so 'rho = 0' would not be a neutral fallback)."""
    a = D.s.values * np.array([par.get(c, np.nan) for c in D.cls])
    out = cell_ll(fam, np.nan_to_num(a), D.p1.values, D.p2.values, D.y1.values, D.y2.values)
    return np.where(np.isnan(a), np.nan, out)


def boot_table(D, fams, rng, base="gauss"):
    """mean ll per pair; for each family, diff vs base x1000 with a 90% interval from resampling games."""
    g = D.groupby("game").agg(n=("ll_gauss", "size"), **{f: (f"ll_{f}", "sum") for f in fams + ["indep"]})
    n = g.n.values
    G = len(g)
    idx = rng.integers(0, G, (NBOOT, G))
    W = np.zeros((NBOOT, G))
    for b in range(NBOOT):
        W[b] = np.bincount(idx[b], minlength=G)
    out = {"n_pairs": int(n.sum()), "n_games": G, "ll_gauss": float(g[base].sum() / n.sum()),
           "ll_indep": float(g["indep"].sum() / n.sum())}
    nb = W @ n
    for f in fams + ["indep"]:
        if f == base:
            continue
        diff = (g[f] - g[base]).values
        est = diff.sum() / n.sum()
        bs = (W @ diff) / nb
        out[f] = (1000 * est, 1000 * np.percentile(bs, 5), 1000 * np.percentile(bs, 95))
    return out


def main():
    t_start = time.time()
    worst, vrows, ind, tconv, finv = verify()
    print(f"verify: max|bvt-scipy|={worst:.2e} indep={ind:.1e} t200-gauss={tconv:.1e} frank={finv:.1e}", flush=True)
    P = build_pairs()
    P["y1"] = P.y1.astype(bool); P["y2"] = P.y2.astype(bool)
    print(f"pairs {len(P):,}, games {P.game.nunique():,}  ({time.time() - t_start:.0f}s)", flush=True)
    print(P.groupby("cls").agg(pairs=("game", "size"), games=("game", "nunique")), flush=True)
    rng = np.random.default_rng(SEED)

    # time blocks WITHIN each sport: a sport's games sorted by start, 5 consecutive equal-count blocks; fold k =
    # block k of every sport. (Global blocks put all 397 soccer games in one block, so the soccer-only classes had no
    # training data when held out; that first run is kept as *_globalblocks.*)
    G = P.groupby("game").agg(t=("t", "min"), sport=("sport", "first")).sort_values("t")
    fold_of = {}
    for sp, d in G.groupby("sport"):
        for i, b in enumerate(np.array_split(d.index.values, NFOLD)):
            fold_of.update({g: i for g in b})
    P["fold"] = P.game.map(fold_of)
    G["fold"] = G.index.map(fold_of)
    fold_info = []
    for i in range(NFOLD):
        rng_txt = "; ".join(f"{sp} {str(d.t.min())[5:10]}..{str(d.t.max())[5:10]}"
                            for sp, d in G[G.fold == i].groupby("sport"))
        fold_info.append((i, rng_txt, "", int((G.fold == i).sum()), int((P.fold == i).sum())))

    fams_all = sorted(set(FIXED) | set(TFAM), key=lambda f: (FIXED + TFAM).index(f))
    for f in fams_all + ["tfit", "indep"]:
        P[f"ll_{f}"] = np.nan
    fold_params, df_choice = {}, {}
    for k in range(NFOLD):
        TR, te = P[P.fold != k], P.fold == k
        TE = P[te]
        trll = {}
        for f in fams_all:
            par = fit_all(f, TR, rng)
            fold_params[(k, f)] = par
            P.loc[te, f"ll_{f}"] = score(f, par, TE)
            if f in TFAM or f == "gauss":
                trll[f] = float(np.nansum(score(f, par, TR)))
        best = max(TFAM, key=lambda f: trll[f])
        df_choice[k] = {"chosen": best, "train_ll_minus_gauss": {f: round(trll[f] - trll["gauss"], 1) for f in TFAM}}
        P.loc[te, "ll_tfit"] = P.loc[te, f"ll_{best}"]
        P.loc[te, "ll_indep"] = np.where(np.isnan(P.loc[te, "ll_gauss"].values), np.nan,
                                         score("gauss", {c: 0.0 for c in TE.cls.unique()}, TE))
        print(f"fold {k}: df chosen {best}; train ll - gauss: {df_choice[k]['train_ll_minus_gauss']} "
              f"({time.time() - t_start:.0f}s)", flush=True)

    # full-sample fits (descriptive): parameters per class, and per-class df profile
    full = {f: fit_all(f, P, rng) for f in fams_all}   # (uses the full sample incl. unscored classes)
    prof = {}
    for cls, d in P.groupby("cls"):
        if d.game.nunique() < MIN_GAMES:
            continue
        dd = d if len(d) <= MAX_FIT else d.iloc[rng.choice(len(d), MAX_FIT, replace=False)]
        lls = {}
        for f in ["gauss"] + TFAM:
            r = fit_param(f, dd)
            lls[f] = float(cell_ll(f, dd.s.values * r, dd.p1.values, dd.p2.values, dd.y1.values, dd.y2.values).sum())
        prof[cls] = {f: round(lls[f] - lls["gauss"], 2) for f in TFAM}
    print("per-class in-sample df profile (ll - gauss):", prof, flush=True)

    report_fams = ["t3", "t5", "t10", "t30", "tfit", "frank", "clayton", "sclayton"]
    excluded = P[P.ll_gauss.isna()].groupby("cls").agg(pairs=("game", "size"), games=("game", "nunique"))
    print("excluded (class not fitted in the training folds):", excluded, flush=True)
    P_all, P = P, P[P.ll_gauss.notna()]
    res = {"overall": boot_table(P, ["gauss"] + report_fams, rng)}
    res["class"] = {c: boot_table(d, ["gauss"] + report_fams, rng) for c, d in P.groupby("cls")}
    res["sport"] = {s: boot_table(d, ["gauss"] + report_fams, rng) for s, d in P.groupby("sport") if len(d) >= 200}
    res["sport_class"] = {f"{s}|{c}": boot_table(d, ["gauss"] + report_fams, rng)
                          for (s, c), d in P.groupby(["sport", "cls"]) if d.game.nunique() >= 50}
    out = {"verify": {"max_abs_err_bvt_vs_scipy": worst, "points": vrows, "indep": ind, "t200_vs_gauss": tconv,
                      "frank_inv": finv},
           "folds": fold_info, "df_choice": df_choice, "full_params": full, "df_profile": prof,
           "fold_params": {f"{k}|{f}": v for (k, f), v in fold_params.items()}, "results": res,
           "n_pairs": len(P), "n_games": int(P.game.nunique()),
           "excluded": excluded.to_dict()}
    (HERE / "results.json").write_text(json.dumps(out, indent=1, default=str))

    # markdown tables
    L = []

    def table(title, items):
        L.append(f"\n### {title}\n")
        L.append("| subset | pairs | games | ll/pair Gauss | indep | " + " | ".join(report_fams) + " |")
        L.append("|---|---|---|---|---|" + "---|" * len(report_fams))
        for nm, r in items:
            cells = [f"{r[f][0]:+.2f} [{r[f][1]:+.2f}, {r[f][2]:+.2f}]" for f in ["indep"] + report_fams]
            L.append(f"| {nm} | {r['n_pairs']:,} | {r['n_games']:,} | {r['ll_gauss']:.4f} | " + " | ".join(cells) + " |")

    table("Overall", [("all same-game pairs", res["overall"])])
    table("By pair class", sorted(res["class"].items(), key=lambda x: -x[1]["n_pairs"]))
    table("By sport", sorted(res["sport"].items(), key=lambda x: -x[1]["n_pairs"]))
    table("By sport x class (>= 50 games)", sorted(res["sport_class"].items(), key=lambda x: -x[1]["n_pairs"]))
    L.append("\n### Full-sample fitted parameters per class (rho for Gauss/t, Kendall tau for Archimedean)\n")
    pf = ["gauss", "t3", "t5", "t10", "t30", "frank", "clayton", "sclayton"]
    L.append("| class | " + " | ".join(pf) + " | best df (in-sample) | ll(best t) - ll(Gauss) |")
    L.append("|---|" + "---|" * (len(pf) + 2))
    for cls in sorted(full["gauss"]):
        bd = max(prof[cls], key=prof[cls].get)
        L.append(f"| {cls} | " + " | ".join(f"{full[f].get(cls, 0):+.3f}" for f in pf) +
                 f" | {bd[1:]} | {prof[cls][bd]:+.2f} |")
    L.append("\n### Global df chosen per fold (training log-likelihood minus Gaussian, summed over training pairs)\n")
    L.append("| fold | test block (game starts by sport, MM-DD) | games | pairs | chosen | " + " | ".join(TFAM) + " |")
    L.append("|---|---|---|---|---|" + "---|" * len(TFAM))
    for (i, a, b, ng, npairs) in fold_info:
        dc = df_choice[i]
        L.append(f"| {i} | {a} | {ng:,} | {npairs:,} | {dc['chosen']} | " +
                 " | ".join(f"{dc['train_ll_minus_gauss'][f]:+.1f}" for f in TFAM) + " |")
    (HERE / "REPORT_tables.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))
    print(f"done in {time.time() - t_start:.0f}s")


if __name__ == "__main__":
    main()

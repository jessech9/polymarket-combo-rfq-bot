"""Does a situation-dependent copula rho predict held-out same-game outcomes better than one pooled rho per class?

    cd totalis-takehome && nice -n 15 python3 experiments/situational_rho/run.py
    -> experiments/situational_rho/results.md (tables), pairs_scored.parquet, results.json

Data: data/hist/pregame_frozen.csv only, games starting before 2026-12-08 20:00 UTC. Pairs are built exactly as in
rfqbot/fitcorr.py. Time-blocked CV: 5 consecutive blocks of games by start time,
cut within each sport (each sport's games split into 5 date-ordered fifths); fit on 4, score the 5th.

Models (all give rho in the class orientation; the pair rho is s * rho):
  indep     rho = 0 (context only)
  pooled    one rho per class (>= 30 training games, else 0, as in production)
  sport     (a) rho per (class, sport), >= 30 training games, else pooled
  feat      (b) rho = tanh(a_c + b_c . x), MLE per class (scipy L-BFGS-B), x = standardized pre-game features +
            sport dummies (sports with >= 30 training games in the class); classes with < 30 games -> pooled
  team_eb   (c) rho = pooled_c + u_team * n/(n + lam); u_team = per-team ML shift shared across classes,
            n = team's training games, lam chosen by leave-one-block-out CV inside the training blocks
  cteam_eb  (c') same with the effect per (class, team)
  team_raw  (d) lam = 0 (no pooling), effect per team shared across classes
  cteam_raw (d') lam = 0, rho per (class, team) fitted on that team's games alone
"""
import itertools, json, pathlib, sys
import numpy as np, pandas as pd
from scipy.special import ndtri
from scipy.optimize import minimize

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rfqbot.corr import classify, kind
from rfqbot.fitcorr import to_market, fit, SEED
from rfqbot.validate_corr import cell_ll, sport_of_game

OUT = pathlib.Path(__file__).resolve().parent
CUT = pd.Timestamp("2026-12-08T20:00:00Z")
SKIP = (None, "nested", "unoriented", "duplicate", "contradiction")
NFOLD = 5
MIN_G = 30
LAMS = [0, 2, 5, 10, 20, 50, 100, 200, 500, 1e9]


def team_key(game, sign):
    toks = game[:-11].split("-")            # drop -YYYY-MM-DD
    if len(toks) < 3 or sign is None:
        return None
    t = toks[-2] if sign == 1 else toks[-1]
    return "-".join(toks[:-2]) + ":" + t      # league (+ 'doubles' etc.) : team abbreviation


def build_pairs():
    H = pd.read_csv(ROOT / "data" / "hist" / "pregame_frozen.csv", low_memory=False)
    H["t"] = pd.to_datetime(H.start.str.replace(" ", "T").str.replace(r"\+00$", "+00:00", regex=True), utc=True,
                            errors="coerce")
    H = H[H.t < CUT].copy()
    # typical line per (league, family): uses lines only (no outcomes)
    med = H[H.line.notna() & H.player.isna()].groupby(["league", "family"]).line.median().to_dict()
    rows, gmeta = [], []
    for g, d0 in H.groupby("game"):
        sport = sport_of_game(d0)
        gmeta.append((g, sport, d0.t.min(), team_key(g, 1), team_key(g, -1)))
        d = d0[(d0.p > 0.03) & (d0.p < 0.97)]
        for a, b in itertools.combinations(list(d.itertuples()), 2):
            if not pd.isna(a.negrisk) and a.negrisk == b.negrisk:
                continue
            ma, mb = to_market(a), to_market(b)
            cls, s = classify((ma, 0), (mb, 0), a.p, b.p)
            if cls in SKIP:
                continue
            za, zb = ndtri(a.p), ndtri(b.p)
            ka, kb = kind(ma), kind(mb)
            sides = [abs(z) for k, z in ((ka, za), (kb, zb)) if k == "side"]
            side_z = float(np.mean(sides)) if sides else 0.0
            trel = 0.0
            for k, m in ((ka, ma), (kb, mb)):
                if k == "gtotal" and m.line is not None:
                    mm = med.get((m.league, m.family))
                    if mm and mm > 0 and m.line > 0:
                        trel = float(np.log(m.line / mm))
                        break
            # focal team: the leg with a team sign ('side' before 'ttotal'); none for total/prop/draw-only pairs
            cand = sorted([(k, m) for k, m in ((ka, ma), (kb, mb)) if k in ("side", "ttotal") and m.team is not None],
                          key=lambda x: x[0])
            tk = team_key(g, cand[0][1].team) if cand else None
            rows.append((g, sport, cls, s, a.p, b.p, bool(a.y), bool(b.y), side_z, max(abs(za), abs(zb)),
                         min(abs(za), abs(zb)), trel, tk))
    P = pd.DataFrame(rows, columns=["game", "sport", "cls", "s", "p1", "p2", "y1", "y2", "side_z", "ext_max",
                                    "ext_min", "total_rel", "team"])
    P["z1"], P["z2"] = ndtri(P.p1), ndtri(P.p2)
    G = pd.DataFrame(gmeta, columns=["game", "sport", "t", "team1", "team2"])
    return P, G


def ll_vec(P, r_cls):
    """per-pair log-lik given rho in class orientation"""
    return cell_ll(P.s.values * np.clip(r_cls, -0.95, 0.95), P.p1.values, P.p2.values, P.y1.values, P.y2.values)


# ---------------- models ----------------
def fit_pooled(TR):
    return {c: fit(d)[0] for c, d in TR.groupby("cls") if d.game.nunique() >= MIN_G}


def pred_pooled(m, D):
    return D.cls.map(m).fillna(0.0).values


def fit_sport(TR, pooled):
    return {k: fit(d)[0] for k, d in TR.groupby(["cls", "sport"]) if d.game.nunique() >= MIN_G}


def pred_sport(m, pooled, D):
    return np.array([m.get((c, sp), pooled.get(c, 0.0)) for c, sp in zip(D.cls, D.sport)])


NUM = ["side_z", "ext_max", "ext_min", "total_rel"]


def design(d, spec):
    cols = [(d[c].values - mu) / sd for c, mu, sd in spec["num"]]
    cols += [(d.sport.values == sp).astype(float) for sp in spec["dum"]]
    return np.column_stack([np.ones(len(d))] + cols)


def fit_feat(TR, pooled):
    out = {}
    for c, d in TR.groupby("cls"):
        if d.game.nunique() < MIN_G:
            continue
        num = [(k, d[k].mean(), d[k].std()) for k in NUM if d[k].std() > 1e-6]
        gs = d.groupby("sport").game.nunique()
        gs = gs[gs >= MIN_G].sort_values(ascending=False)
        spec = {"num": num, "dum": list(gs.index[1:])}       # largest sport is the reference
        X = design(d, spec)
        args = (d.s.values, d.p1.values, d.p2.values, d.y1.values, d.y2.values)

        def nll(w):
            r = np.clip(np.tanh(X @ w), -0.95, 0.95)
            return -cell_ll(args[0] * r, *args[1:]).sum() + 0.5 * np.sum(w[1:] ** 2)   # negligible ridge (stability)

        w0 = np.zeros(X.shape[1]); w0[0] = np.arctanh(np.clip(pooled.get(c, 0.0), -0.9, 0.9))
        res = minimize(nll, w0, method="L-BFGS-B", bounds=[(-3, 3)] * X.shape[1])
        out[c] = {"spec": spec, "w": res.x, "names": ["const"] + [k for k, _, _ in num] + spec["dum"],
                  "n_games": int(d.game.nunique())}
    return out


def pred_feat(m, pooled, D):
    r = D.cls.map(pooled).fillna(0.0).values.copy()
    for c, e in m.items():
        i = (D.cls == c).values
        if i.any():
            r[i] = np.tanh(design(D[i], e["spec"]) @ e["w"])
    return r


UGRID = np.round(np.arange(-1.9, 1.9001, 0.025), 4)


def raw_effects(TR, pooled, key):
    """per-key ML shift u (rho = pooled_c + u, clipped to +/-0.95), grid search; returns DataFrame key -> u, n_games"""
    d = TR[TR[key].notna()]
    if not len(d):
        return pd.DataFrame(columns=["u", "n"])
    codes, uniq = pd.factorize(d[key])
    base = d.cls.map(pooled).fillna(0.0).values
    L = np.empty((len(uniq), len(UGRID)))
    for j, u in enumerate(UGRID):
        L[:, j] = np.bincount(codes, ll_vec(d, base + u), minlength=len(uniq))
    # ties (flat likelihood, e.g. after clipping): choose the u closest to 0
    best = L.max(1, keepdims=True)
    u = np.array([UGRID[np.flatnonzero(row >= b - 1e-9)][np.argmin(np.abs(UGRID[np.flatnonzero(row >= b - 1e-9)]))]
                  for row, b in zip(L, best[:, 0])])
    n = d.groupby(codes).game.nunique().values
    return pd.DataFrame({"u": u, "n": n}, index=uniq)


def pred_eff(E, lam, pooled, D, key):
    base = D.cls.map(pooled).fillna(0.0).values
    u = D[key].map(E.u).fillna(0.0).values
    n = D[key].map(E.n).fillna(0.0).values
    w = np.where(n > 0, n / np.maximum(n + lam, 1e-12), 0.0)     # lam = 0: full raw effect for seen keys
    return base + u * w


def choose_lam(TR, key, blocks):
    """leave-one-training-block-out CV of lam (only training blocks used)"""
    tot = np.zeros(len(LAMS))
    for b in blocks:
        itr, ite = TR[TR.block != b], TR[TR.block == b]
        pl = fit_pooled(itr)
        E = raw_effects(itr, pl, key)
        for j, lam in enumerate(LAMS):
            tot[j] += ll_vec(ite, pred_eff(E, lam, pl, ite, key)).sum()
    return LAMS[int(np.argmax(tot))], tot


# ---------------- evaluation ----------------
MODELS = ["indep", "pooled", "sport", "feat", "team_eb", "cteam_eb", "team_raw", "cteam_raw"]


def main():
    P, G = build_pairs()
    P["cteam"] = np.where(P.team.notna(), P.cls + "|" + P.team.fillna(""), None)
    G = G.sort_values("t").reset_index(drop=True)
    # time blocks cut within each sport (soccer history covers only Nov 3-8, so global date blocks would leave
    # soccer-only classes with no training data in one fold): block k = k-th fifth of that sport's games by start
    G["rk"] = G.groupby("sport").cumcount()
    G["ns"] = G.groupby("sport").game.transform("size")
    G["block"] = np.minimum(G.rk * NFOLD // G.ns, NFOLD - 1)
    P = P.merge(G[["game", "block"]], on="game")
    print(f"{G.game.nunique()} games, {len(P)} pairs", flush=True)
    log, scored, fold_info, feat_coefs = [], [], [], {}
    for b in range(NFOLD):
        TR, TE = P[P.block != b], P[P.block == b].copy()
        pooled = fit_pooled(TR)
        sp = fit_sport(TR, pooled)
        fe = fit_feat(TR, pooled)
        r = {"indep": np.zeros(len(TE)), "pooled": pred_pooled(pooled, TE), "sport": pred_sport(sp, pooled, TE),
             "feat": pred_feat(fe, pooled, TE)}
        inner = [x for x in range(NFOLD) if x != b]
        info = {"block": b, "start": str(G[G.block == b].t.min()), "end": str(G[G.block == b].t.max()),
                "games": int(TE.game.nunique()), "pairs": int(len(TE))}
        for key, nm in (("team", "team"), ("cteam", "cteam")):
            lam, tot = choose_lam(TR, key, inner)
            E = raw_effects(TR, pooled, key)
            r[f"{nm}_eb"] = pred_eff(E, lam, pooled, TE, key)
            r[f"{nm}_raw"] = pred_eff(E, 0, pooled, TE, key)
            info[f"lam_{nm}"] = lam
            info[f"inner_ll_{nm}"] = {str(l): round(float(t), 2) for l, t in zip(LAMS, tot)}
            cov = TE[key].isin(E.index)
            info[f"test_pairs_with_trained_{nm}"] = float(cov.mean())
        for m in MODELS:
            TE[f"r_{m}"] = r[m]
            TE[f"ll_{m}"] = ll_vec(TE, r[m]) if m != "indep" else cell_ll(0.0, TE.p1.values, TE.p2.values,
                                                                          TE.y1.values, TE.y2.values)
        scored.append(TE)
        fold_info.append(info)
        feat_coefs[b] = {c: dict(zip(e["names"], np.round(e["w"], 3).tolist())) for c, e in fe.items()}
        print(info, flush=True)
    S = pd.concat(scored)
    keep = ["game", "sport", "cls", "s", "p1", "p2", "y1", "y2", "team", "block"] + \
           [f"r_{m}" for m in MODELS] + [f"ll_{m}" for m in MODELS]
    S[keep].to_parquet(OUT / "pairs_scored.parquet", index=False)

    rng = np.random.default_rng(SEED)

    def compare(d, a, base="pooled", nb=2000):
        g = d.groupby("game").agg(n=("ll_pooled", "size"), da=(f"ll_{a}", "sum"), db=(f"ll_{base}", "sum"))
        diff, n = (g.da - g.db).values, g.n.values
        est = diff.sum() / n.sum()
        idx = rng.integers(0, len(g), (nb, len(g)))
        bs = diff[idx].sum(1) / n[idx].sum(1)
        return 1000 * est, 1000 * np.percentile(bs, 5), 1000 * np.percentile(bs, 95)

    def table(groups, title):
        out = [f"\n### {title}\n", "| subset | pairs | games | pooled ll/pair | " +
               " | ".join(m for m in MODELS if m != "pooled") + " |",
               "|---|---|---|---|" + "---|" * (len(MODELS) - 1)]
        res = {}
        for nm, d in groups:
            cells, res[nm] = [], {"pairs": len(d), "games": int(d.game.nunique()), "pooled": float(d.ll_pooled.mean())}
            for m in MODELS:
                if m == "pooled":
                    continue
                e, lo, hi = compare(d, m)
                res[nm][m] = [e, lo, hi]
                star = "**" if (lo > 0 or hi < 0) else ""
                cells.append(f"{star}{e:+.1f} [{lo:+.1f}, {hi:+.1f}]{star}")
            out.append(f"| {nm} | {len(d):,} | {d.game.nunique():,} | {d.ll_pooled.mean():.4f} | " + " | ".join(cells) + " |")
        return out, res

    md = ["# Situational rho: held-out results (generated by run.py)\n",
          f"{G.game.nunique():,} games, {len(S):,} same-game pairs, {NFOLD} time blocks (cut within sport). Cells: mean held-out "
          "log-likelihood per pair minus pooled, x1000, [90% game-bootstrap interval]. Positive = better than pooled. "
          "Bold = interval excludes 0.\n"]
    t, r_all = table([("all", S)], "Overall")
    md += t
    sports = [(s, d) for s, d in S.groupby("sport") if d.game.nunique() >= 30]
    t, r_sp = table(sorted(sports, key=lambda x: -len(x[1])), "By sport")
    md += t
    classes = [(c, d) for c, d in S.groupby("cls") if d.game.nunique() >= 100]
    t, r_cl = table(sorted(classes, key=lambda x: -len(x[1])), "By class (classes with >= 100 held-out games)")
    md += t
    t, r_tm = table([("pairs with a focal team", S[S.team.notna()]), ("pairs without", S[S.team.isna()])],
                    "Pairs with / without a team leg")
    md += t
    # folds
    md += ["\n### Folds\n", "| block | first start | last start | games | pairs | lam team | lam class x team | "
           "test pairs whose team was in training | same, class x team |", "|---|---|---|---|---|---|---|---|---|"]
    for f in fold_info:
        md.append(f"| {f['block']} | {f['start'][:16]} | {f['end'][:16]} | {f['games']} | {f['pairs']:,} | "
                  f"{f['lam_team']:g} | {f['lam_cteam']:g} | {f['test_pairs_with_trained_team']:.0%} | "
                  f"{f['test_pairs_with_trained_cteam']:.0%} |")
    md.append("\nBlock date ranges by sport (first start date of each block):\n")
    for sp_, d in G.groupby("sport"):
        md.append(f"- {sp_} ({len(d)} games): " + ", ".join(f"b{k} {x.t.min():%m-%d}..{x.t.max():%m-%d}"
                                                          for k, x in d.groupby("block")))
    md.append("\nInner-CV log-likelihood (sum over the 4 inner held-out blocks) by lam, relative to lam = inf "
              "(= pooled):\n")
    md.append("| block | key | " + " | ".join(f"{l:g}" for l in LAMS) + " |")
    md.append("|---|---|" + "---|" * len(LAMS))
    for f in fold_info:
        for nm in ("team", "cteam"):
            v = f[f"inner_ll_{nm}"]; ref = v[str(LAMS[-1])]
            md.append(f"| {f['block']} | {nm} | " + " | ".join(f"{v[str(l)] - ref:+.1f}" for l in LAMS) + " |")
    # data size per team
    T = pd.concat([G[["game", "team1"]].rename(columns={"team1": "team"}), G[["game", "team2"]].rename(columns={"team2": "team"})])
    T = T[T.team.notna()]
    gpt = T.groupby("team").game.nunique()
    q = gpt.describe(percentiles=[.25, .5, .75, .9, .99])
    md += ["\n### Games per team (all 5 blocks)\n",
           f"{len(gpt):,} teams/players. Mean {q['mean']:.1f}, median {q['50%']:.0f}, 25% {q['25%']:.0f}, 75% {q['75%']:.0f}, "
           f"90% {q['90%']:.0f}, 99% {q['99%']:.0f}, max {q['max']:.0f}.\n",
           "| games per team | teams | share of teams |", "|---|---|---|"]
    for lo, hi in ((1, 1), (2, 2), (3, 4), (5, 9), (10, 19), (20, 10**6)):
        k = ((gpt >= lo) & (gpt <= hi)).sum()
        md.append(f"| {lo}{'' if lo == hi else ('+' if hi > 1000 else f'-{hi}')} | {k:,} | {k / len(gpt):.0%} |")
    md.append("\nBy sport (median / 90th pct games per team):\n")
    T = T.merge(G[["game", "sport"]], on="game")
    for sp_, d in T.groupby("sport"):
        x = d.groupby("team").game.nunique()
        md.append(f"- {sp_}: {len(x):,} teams, median {x.median():.0f}, 90% {x.quantile(.9):.0f}, max {x.max()}")
    pct = S.groupby("team").game.nunique()
    # class x team cells
    ct = P[P.cteam.notna()].groupby("cteam").game.nunique()
    md.append(f"\nClass x team cells: {len(ct):,}, median {ct.median():.0f} games, {(ct >= 30).mean():.0%} have >= 30 games.")
    # pooled rho per fold, feature coefficients (last fold) for reading
    md.append("\n### Feature model coefficients (tanh scale, standardized features), per fold\n")
    for b, cf in feat_coefs.items():
        md.append(f"- block {b}: " + "; ".join(f"{c}: " + ", ".join(f"{k} {v:+.2f}" for k, v in w.items())
                                             for c, w in cf.items()))
    (OUT / "results.md").write_text("\n".join(md) + "\n")
    json.dump({"overall": r_all, "sport": r_sp, "class": r_cl, "folds": fold_info, "feat_coefs": feat_coefs},
              open(OUT / "results.json", "w"), indent=1, default=float)
    print("\n".join(md))


if __name__ == "__main__":
    main()

"""Follow-up views on pairs_scored.parquet (written by run.py): game-weighted score, ex-soccer, sport x class cells.
    nice -n 15 python3 experiments/situational_rho/extra.py  -> experiments/situational_rho/extra.md
"""
import pathlib
import numpy as np, pandas as pd

OUT = pathlib.Path(__file__).resolve().parent
S = pd.read_parquet(OUT / "pairs_scored.parquet")
M = ["sport", "feat", "team_eb", "cteam_eb", "team_raw", "cteam_raw"]
rng = np.random.default_rng(20261208)


def per_pair(d, m, nb=2000):
    g = d.groupby("game").agg(n=("ll_pooled", "size"), a=(f"ll_{m}", "sum"), b=("ll_pooled", "sum"))
    diff, n = (g.a - g.b).values, g.n.values
    idx = rng.integers(0, len(g), (nb, len(g)))
    bs = diff[idx].sum(1) / n[idx].sum(1)
    return 1000 * diff.sum() / n.sum(), 1000 * np.percentile(bs, 5), 1000 * np.percentile(bs, 95)


def per_game(d, m, nb=2000):
    """each game weighs the same: mean over games of the game's mean per-pair difference"""
    g = d.groupby("game").agg(a=(f"ll_{m}", "mean"), b=("ll_pooled", "mean"))
    diff = (g.a - g.b).values
    idx = rng.integers(0, len(g), (nb, len(g)))
    bs = diff[idx].mean(1)
    return 1000 * diff.mean(), 1000 * np.percentile(bs, 5), 1000 * np.percentile(bs, 95)


def fmt(t):
    e, lo, hi = t
    b = "**" if lo > 0 or hi < 0 else ""
    return f"{b}{e:+.1f} [{lo:+.1f}, {hi:+.1f}]{b}"


md = ["# Follow-up views (extra.py)\n", "Same scored pairs as results.md. x1000 difference vs pooled, 90% game bootstrap.\n",
      "| view | games | " + " | ".join(M) + " |", "|---|---|" + "---|" * len(M)]
for nm, d, f in [("all, per pair", S, per_pair), ("all, per game (equal game weight)", S, per_game),
                 ("excluding soccer, per pair", S[S.sport != "soccer"], per_pair),
                 ("excluding soccer, per game", S[S.sport != "soccer"], per_game)]:
    md.append(f"| {nm} | {d.game.nunique():,} | " + " | ".join(fmt(f(d, m)) for m in M) + " |")

md += ["\n## Sport x class cells (>= 50 held-out games), by sport and feature models; rho shown = mean |rho| used\n",
       "| sport | class | pairs | games | pooled rho (mean, class orient.) | sport rho | sport vs pooled | feat vs pooled |",
       "|---|---|---|---|---|---|---|---|"]
for (sp, c), d in S.groupby(["sport", "cls"]):
    if d.game.nunique() < 50:
        continue
    md.append(f"| {sp} | {c} | {len(d):,} | {d.game.nunique():,} | {(d.r_pooled).mean():+.2f} | {(d.r_sport).mean():+.2f} | "
              f"{fmt(per_pair(d, 'sport'))} | {fmt(per_pair(d, 'feat'))} |")

# how far the shrunk team effects move rho
d = S[S.team.notna()]
md += ["\n## Size of the team adjustments on held-out pairs\n",
       f"team_eb |rho - pooled|: mean {np.abs(d.r_team_eb - d.r_pooled).mean():.3f}, 90th pct "
       f"{np.abs(d.r_team_eb - d.r_pooled).quantile(.9):.3f}; team_raw: mean {np.abs(d.r_team_raw - d.r_pooled).mean():.3f}, "
       f"90th pct {np.abs(d.r_team_raw - d.r_pooled).quantile(.9):.3f}; share of held-out team pairs with any adjustment "
       f"(team seen in training): {(np.abs(d.r_team_raw - d.r_pooled) > 1e-9).mean():.0%}."]
(OUT / "extra.md").write_text("\n".join(md) + "\n")
print("\n".join(md))

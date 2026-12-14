"""Is our fair right? Compare it with the executed price on every settled pre-game parlay trade (not just ours).

Input: experiments/challenger/curve_data.parquet, written by wouldwin_curve.py (every pre-game market trade where the
requester bought the parlay, Dec 8 20:00 - Dec 11 21:00 UTC, with our fair at the time, executed price, outcome).
Output: reports/CALIBRATION_MARKET.md
"""
import pathlib
import numpy as np, pandas as pd, statsmodels.api as sm
HERE = pathlib.Path(__file__).resolve().parent
D = pd.read_parquet(HERE / "curve_data.parquet")
D = D[(D.price > 0) & (D.price < 1)]
L = [f"# Our fair vs the market's executed price ({len(D):,} settled pre-game parlay trades, market-wide)", "",
     "| window | trades | our fair (mean) | executed price (mean) | actual hit rate | Brier, our fair | Brier, executed price |",
     "|---|---|---|---|---|---|---|"]
for w, g in [("all", D)] + list(D.groupby("w")):
    L.append(f"| {w} | {len(g):,} | {g.fair0.mean():.1%} | {g.price.mean():.1%} | {g.hit.mean():.1%} | "
             f"{((g.fair0 - g.hit) ** 2).mean():.4f} | {((g.price - g.hit) ** 2).mean():.4f} |")
D["rel"] = pd.cut(D.price / D.fair0 - 1, [-9, -.1, 0, .1, .25, .5, 99],
                  labels=["more than 10% below", "0-10% below", "0-10% above", "10-25% above", "25-50% above", "more than 50% above"])
L += ["", "Where the market's executed price disagreed with our fair, who was right?", "",
      "| executed price vs our fair | trades | our fair | executed price | actual hit rate |", "|---|---|---|---|---|"]
for k, g in D.groupby("rel", observed=True):
    L.append(f"| {k} | {len(g):,} | {g.fair0.mean():.1%} | {g.price.mean():.1%} | {g.hit.mean():.1%} |")
lg = lambda p: np.log(np.clip(p, 1e-4, 1 - 1e-4) / (1 - np.clip(p, 1e-4, 1 - 1e-4)))
X = sm.add_constant(pd.DataFrame({"logit(our fair)": lg(D.fair0), "logit(executed price)": lg(D.price)}))
m = sm.Logit(D.hit, X).fit(disp=0, cov_type="cluster", cov_kwds={"groups": pd.factorize(D.condition_id)[0]})
L += ["", "Logistic regression of 'parlay hit' on both (standard errors clustered by combo):", "",
      "| | coefficient | std. error |", "|---|---|---|"]
L += [f"| {k} | {m.params[k]:.2f} | {m.bse[k]:.2f} |" for k in m.params.index]
out = pathlib.Path(__file__).resolve().parents[2] / "reports" / "CALIBRATION_MARKET.md"
out.write_text("\n".join(L) + "\n"); print("\n".join(L))

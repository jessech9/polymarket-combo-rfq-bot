# Copula family for same-game pairs: Gaussian vs tail-dependent alternatives

Run by a review subagent on 2026-12-09. Data: `data/hist/pregame_frozen.csv` (games before 2026-12-08 20:00 UTC),
pairs built exactly as in `rfqbot/fitcorr.py`; 442,984 scored pairs in 4,492 games (prop classes excluded: too few
games). Five time blocks per sport; fit on four, score the fifth. Score: held-out log-likelihood per pair vs Gaussian,
x1000, 90% interval from resampling games. Bivariate t CDF checked against scipy (max error 5.8e-7). Script: `run.py`;
all tables in `REPORT_tables.md`.

| vs Gaussian | independence | t3 | t10 | t30 | t, df fitted per fold (7-10) | Frank | Clayton | survival Clayton |
|---|---|---|---|---|---|---|---|---|
| all pairs | -18.9 | -0.01 [-0.27, +0.26] | +0.08 [-0.04, +0.21] | -0.12 [-0.24, -0.00] | +0.03 [-0.09, +0.17] | -0.78 [-0.99, -0.59] | +0.05 [-0.30, +0.43] | -1.79 [-2.24, -1.36] |

- t helps only in soccer team-total classes (side_teamtotal +0.36, teamtotal_teamtotal +0.30 with fitted df), where
  Clayton does better still (+2.11 on side_teamtotal): an asymmetry (a team winning goes with its own goals), not
  symmetric tail dependence. t hurts slightly in hockey (-0.43) and side_side at df 3 (-0.48).
- df = 2 is rejected in every fold; fitted rho is within +/-0.03 of the Gaussian rho.
- Price effect: at rho 0.42 with legs at 0.15 and 0.20, Gaussian P(both) = 0.0628; t5 adds +0.0046 (+7%).

**Verdict:** no meaningful gain from tail dependence; keep the Gaussian copula. Caveat: pairs cannot test whether
blowouts move three or more legs together; that needs a likelihood over 3+ legs per game.

# Does a situation-dependent rho beat one pooled rho per class?

Run by a review subagent on 2026-12-08/09. Data: `data/hist/pregame_frozen.csv` (games before 2026-12-08 20:00 UTC),
449,688 same-game pairs in 4,496 games, built exactly as in `rfqbot/fitcorr.py`. Five time blocks per sport; fit on
four, score the fifth. Score: held-out log-likelihood per pair of the observed outcome, difference vs the pooled
(frozen) model x1000, 90% interval from resampling games. Pooled vs independence: -18.7. Script: `run.py`
(`nice -n 15 python3 experiments/situational_rho/run.py`, ~16 min), tables in `results.md` and `extra.md`.

| challenger | all pairs | games weighted equally | where it wins / loses |
|---|---|---|---|
| (a) rho per (class, sport) | -1.1 [-2.2, -0.2] | +1.6 [+0.4, +2.7] | + esports 10.7, tennis 6.3, hockey 3.1; - basketball 6.4, other 17 (side_side) |
| (b) rho = tanh(a + b . features) | +0.1 [-1.1, +1.1] | -0.4 | features (favourite strength, leg extremeness, line vs typical) carry little; sport dummies do the work |
| (c) per-team effect, empirical-Bayes shrinkage (lambda by inner CV: 20-100) | +0.3 [-0.3, +0.9] | +0.5 [+0.2, +0.8] | tiny |
| (d) per-team rho, no pooling | -13.2 [-17.9, -8.9] | -31.1 | worse in every sport |

Data per team: 3,980 teams/players, median 1 game (57% exactly one), 90th percentile 5, max 30; NBA/NHL teams ~15-16.
None of the 8,332 (class, team) cells has 30 games. Unshrunk team shifts average 0.145 in rho (noise); CV shrinkage
cuts them to 0.025.

Biggest single miss: basketball side_side (-124 for the sport model). The side_side class mixes nearly deterministic
pairs (moneyline x spread of one team) with loose ones (first half x full game); a rho fitted to one mix breaks when
the mix changes.

**Verdict:** keep the pooled table. Per-team correlation is not estimable at this data size; shrinkage makes it
harmless but adds nothing. Next improvement: split side_side by market-family pair; optionally sport-specific side x
total for esports and tennis.

# Same-game correlation fit

Gaussian-copula rho per pair class, maximum likelihood on resolved games (pre-game prices, outcomes). 4,771 games that started before the RFQ recording began (2026-12-08 20:00 UTC), 57,927 markets. 90% interval from a cluster bootstrap over games (200 draws). `ll gain` = log-likelihood improvement over rho = 0.

| class | rho | se | 90% interval | pairs | games | ll gain |
|---|---|---|---|---|---|---|
| cross_game | +0.00 | 0.02 | [-0.03, +0.03] | 11,668 | 7,701 | 0.0 |
| draw_total | -0.13 | 0.06 | [-0.24, -0.01] | 5,324 | 397 | 9.0 |
| prop_prop | -0.04 | 0.04 | [-0.09, +0.03] | 2,327 | 24 | 0.5 |
| prop_same_player | +0.12 | 0.13 | [-0.08, +0.34] | 321 | 18 | 0.8 |
| prop_total | +0.04 | 0.09 | [-0.09, +0.20] | 4,056 | 20 | 1.3 |
| side_side | +0.69 | 0.02 | [+0.65, +0.73] | 59,974 | 4,491 | 4866.1 |
| side_teamtotal | +0.41 | 0.02 | [+0.37, +0.44] | 58,167 | 397 | 806.2 |
| side_total_dog | +0.08 | 0.03 | [+0.04, +0.13] | 151,791 | 2,425 | 112.7 |
| side_total_fav | +0.00 | 0.05 | [-0.08, +0.09] | 40,690 | 2,394 | 0.0 |
| teamtotal_teamtotal | +0.34 | 0.04 | [+0.27, +0.39] | 27,581 | 397 | 336.8 |
| teamtotal_total | +0.48 | 0.03 | [+0.44, +0.53] | 77,481 | 397 | 1903.1 |
| total_total | +0.51 | 0.04 | [+0.44, +0.57] | 21,976 | 396 | 611.8 |

`cross_game` is a control (pairs from different games, same league and day): it should be near 0, which supports pricing legs from different games as independent.

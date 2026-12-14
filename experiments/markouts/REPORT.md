# Markouts on executed RFQs (20261208-20 to 20261211-21 UTC)

33380 executed RFQs priced by the frozen pricer; 28208 settled. Maker markout in cents per share (positive = the maker gained); mean [median]. Settlement: mean over settled trades, with its standard error.

| group | n | at fill | +1m | +5m | +30m | settlement (mean) |
|---|---|---|---|---|---|---|
| all | 33380 | +0.83 [+0.32] | +0.66 [+0.29] | +0.64 [+0.22] | +0.56 [+0.20] | +3.14 +/- 0.21 (n=28208) |
| pre-game | 19770 | +0.33 [+0.19] | +0.32 [+0.19] | +0.29 [+0.18] | +0.04 [+0.17] | +3.03 +/- 0.28 (n=16025) |
| in play | 13610 | +1.56 [+0.77] | +1.18 [+0.67] | +1.17 [+0.54] | +1.37 [+0.78] | +3.28 +/- 0.31 (n=12183) |
| pre-game basketball | 2016 | +0.48 [+0.13] | +0.48 [+0.13] | +0.46 [+0.14] | +0.31 [+0.12] | +8.47 +/- 0.80 (n=1875) |
| pre-game esports | 1508 | +0.66 [+0.48] | +0.62 [+0.47] | +0.56 [+0.44] | +0.54 [+0.41] | +3.87 +/- 1.16 (n=1338) |
| pre-game football | 298 | +0.32 [+0.22] | +0.33 [+0.22] | +0.34 [+0.22] | +0.35 [+0.22] | +8.29 +/- 5.29 (n=97) |
| pre-game hockey | 502 | +0.10 [+0.11] | +0.10 [+0.11] | +0.10 [+0.11] | +0.04 [+0.11] | -10.74 +/- 2.01 (n=421) |
| pre-game mixed | 1330 | +0.34 [+0.35] | +0.33 [+0.34] | +0.06 [+0.29] | +0.04 [+0.25] | -0.64 +/- 1.30 (n=1055) |
| pre-game mma | 220 | +0.46 [+0.35] | +0.46 [+0.35] | +0.46 [+0.35] | +0.47 [+0.37] | +nan +/- nan (n=0) |
| pre-game other | 78 | +1.05 [+0.79] | +1.06 [+0.79] | +1.07 [+0.80] | +0.91 [+0.67] | -0.77 +/- 8.07 (n=43) |
| pre-game soccer | 13504 | +0.26 [+0.17] | +0.25 [+0.17] | +0.25 [+0.16] | -0.08 [+0.15] | +3.09 +/- 0.32 (n=10904) |
| pre-game tennis | 314 | +0.66 [+0.44] | +0.55 [+0.42] | +0.44 [+0.38] | +0.40 [+0.33] | -5.91 +/- 2.54 (n=292) |
| pre-game 2 legs | 7545 | +0.10 [+0.19] | +0.09 [+0.19] | +0.02 [+0.17] | -0.26 [+0.16] | +2.61 +/- 0.60 (n=5713) |
| pre-game 3 legs | 3653 | +0.42 [+0.15] | +0.42 [+0.15] | +0.42 [+0.15] | +0.03 [+0.15] | +3.69 +/- 0.68 (n=3044) |
| pre-game 4-5 legs | 4301 | +0.47 [+0.17] | +0.46 [+0.17] | +0.45 [+0.16] | +0.27 [+0.16] | +3.78 +/- 0.50 (n=3671) |
| pre-game 6+ legs | 4271 | +0.50 [+0.23] | +0.49 [+0.23] | +0.49 [+0.22] | +0.35 [+0.20] | +2.39 +/- 0.33 (n=3597) |

## Requester toxicity (pre-game, standardized 30-minute markout)

First half: 9622 trades from 3108 requesters; overall mean +0.0108, between-requester sd 0.0558, within-requester sd 0.1392. Median shrinkage weight on a requester's own mean: 0.24.
Requesters seen in both halves: 1521 (6993 second-half trades). Correlation of first-half posterior with second-half mean markout: +0.04 (trade-weighted covariance +2.22e-03).

| first-half posterior tercile | second-half trades | second-half mean 30m markout |
|---|---|---|
| least toxic | 2358 | -0.0034 |
| middle | 1695 | +0.0039 |
| most toxic | 2940 | +0.7549 |
| not seen in first half | 2629 | +0.0014 |

## Busiest requesters (whole window)

| requester | trades | mean edge at fill (c) | mean 30m markout (c) | share in play |
|---|---|---|---|---|
| req_6c8bbb89... | 1823 | +0.68 | +0.96 | 28% |
| req_4edb4a8f... | 621 | +0.75 | +0.21 | 36% |
| req_b12722c0... | 330 | +0.27 | +0.20 | 0% |
| req_b7a62159... | 206 | +0.65 | +0.08 | 32% |
| req_87af3d24... | 162 | +0.32 | +0.27 | 39% |
| req_c1135304... | 132 | +2.79 | +5.16 | 99% |
| req_313e4edc... | 129 | -1.62 | -1.58 | 2% |
| req_ddd25080... | 126 | +0.46 | -0.70 | 28% |
| req_7dce1e38... | 123 | +5.40 | -3.00 | 67% |
| req_da62fa31... | 120 | +1.58 | -1.59 | 78% |

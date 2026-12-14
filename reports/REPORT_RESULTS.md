# Backtest results

Data: 52 hours of the live Polymarket combo RFQ feed, 20261210-00 to 20261212-03 UTC. Replay sample for non-traded RFQs: 0.5%. Capital $50,000. Correlation scale 1 (1 = fitted).

## RFQ funnel

| | count | note |
|---|---|---|
| RFQs received | 66,068,038 | exact; includes the ~1/s re-sends from open slips |
| quoted | 29,351,747 | estimated from the replay sample |
| rejected | 36,275,558 | reasons below |
| expired | 29,340,400 | quoted, requester never accepted any quote |
| lost to a better quote | 10,708 | RFQ traded at a better price than ours |
| declined at last look | 1 | we were best, fair moved through our price |
| executed | 638 | |

Quote rate 44.7% of RFQs. Execution rate 0.002% of quotes. Of the 22,905 RFQs that traded, we quoted 11,347 and won 638 (5.6% of those we quoted).

Reject reasons (weighted):

| reason | RFQs | share |
|---|---|---|
| game in play (leg prices too slow) | 25,686,334 | 70.8% |
| leg spread too wide | 9,393,764 | 25.9% |
| request below minimum size | 589,350 | 1.6% |
| limit full: game | 246,271 | 0.7% |
| more than 15 legs | 212,460 | 0.6% |
| no recent leg price | 78,511 | 0.2% |
| fair outside quotable range | 59,463 | 0.2% |
| limit full: combo | 7,203 | 0.0% |
| unknown leg (no metadata) | 2,202 | 0.0% |

## P&L

| | $ |
|---|---|
| expected P&L at fill (edge vs our fair) | 1,614.78 |
| finished-game cohort: fills whose games were all scheduled to end 6 h before the last settlement check | 376 of 638 fills |
| realized P&L of the cohort (376 of 376 resolved) | -2,101.16 |
| expected P&L of the cohort (edge at fill) | 925.15 |
| open positions, mark to market | 235.52 |
| max downswing (peak to trough, realized + MTM) | 2,661.07 |
| max upswing (trough to peak) | 1,624.54 |
| notional filled | 10,857.39 |

![P&L](pnl.png)

## Inventory and correlated exposure over time

![exposure](exposure.png)

| | max | at end |
|---|---|---|
| collateral at risk ($) | 24,735 | 17,826 |
| open positions | 240 | 218 |
| largest game exposure ($) | 2,019 | 1,941 |
| largest market delta ($/1.00) | 898 | 898 |
| games with exposure | 254 | 211 |
| pending quotes, gross max loss ($, replayed quotes) | 144,433 | 103,157 |
| pending, expected ($) | 4 | 2 |

Loss distribution of the open book at the end (Monte Carlo, 4,000 draws). 'model' uses the same same-game correlations as pricing; 'independent' treats every leg as independent. The gap is the correlated exposure.

| | mean P&L | VaR 95% | VaR 99% | CVaR 99% | worst draw |
|---|---|---|---|---|---|
| model | 200 | 1,795 | 2,618 | 2,981 | 3,557 |
| independent | 696 | 1,522 | 2,341 | 2,679 | 3,743 |

## Results by market type (sport of the legs; 'mixed' = several sports)

| sport | replayed (weighted) | quoted | quote_rate | fills | notional | expected_pnl | settled | realized_pnl | exp_pnl_settled |
|---|---|---|---|---|---|---|---|---|---|
| soccer | 18,280,271 | 17,489,409 | 95.7% | 377 | 6,324 | 1,071.12 | 219 | -598.31 | 622.19 |
| mixed | 5,258,380 | 5,191,340 | 98.7% | 104 | 1,003 | 142.65 | 58 | -219.75 | 73.01 |
| esports | 2,438,346 | 2,408,907 | 98.8% | 79 | 1,846 | 179.62 | 54 | -256.31 | 134.63 |
| basketball | 1,460,744 | 1,449,830 | 99.3% | 33 | 581 | 95.91 | 14 | -294.89 | 34.92 |
| football | 1,226,869 | 1,226,249 | 99.9% | 20 | 195 | 29.77 | 14 | 157.18 | 5.71 |
| hockey | 739,929 | 738,323 | 99.8% | 4 | 99 | 10.99 | 1 | -499.00 | 4.16 |
| other | 418,060 | 416,660 | 99.7% | 6 | 35 | 4.45 | 5 | 24.10 | 3.78 |
| mma | 306,831 | 306,428 | 99.9% | 3 | 15 | 1.49 | 0 | 0.00 | 0.00 |
| tennis | 124,604 | 124,601 | 100.0% | 12 | 760 | 78.77 | 11 | -414.18 | 46.76 |
| (legs not priced) | 35,373,271 | 0 | 0.0% | 0 | 0 | 0.00 | 0 | 0.00 | 0.00 |

## Results by same-game legs (True = at least two legs from one game)

| same_game | replayed (weighted) | quoted | quote_rate | fills | notional | expected_pnl | settled | realized_pnl | exp_pnl_settled |
|---|---|---|---|---|---|---|---|---|---|
| False | 55,910,969 | 19,699,916 | 35.2% | 260 | 5,131 | 594.97 | 140 | -1,198.66 | 283.88 |
| True | 9,716,336 | 9,651,831 | 99.3% | 378 | 5,726 | 1,019.81 | 236 | -902.50 | 641.27 |

## Results by combo size (legs)

| size_bucket | replayed (weighted) | quoted | quote_rate | fills | notional | expected_pnl | settled | realized_pnl | exp_pnl_settled |
|---|---|---|---|---|---|---|---|---|---|
| 2 | 53,223,143 | 26,074,480 | 49.0% | 355 | 6,379 | 864.41 | 191 | -1,734.25 | 456.78 |
| 3 | 5,160,326 | 1,362,908 | 26.4% | 66 | 1,773 | 250.16 | 46 | -367.67 | 132.90 |
| 4-5 | 3,591,458 | 1,124,889 | 31.3% | 88 | 1,671 | 250.17 | 65 | -139.85 | 185.33 |
| 6-8 | 2,183,210 | 562,492 | 25.8% | 74 | 679 | 145.28 | 45 | 47.88 | 89.42 |
| 9+ | 1,469,168 | 226,978 | 15.4% | 55 | 355 | 104.76 | 29 | 92.72 | 60.72 |

## Pricing check against executed RFQs

For RFQs that traded (requester BUY), the winning maker's price divided by our fair value. Above 1 means the market charged more than our fair.

| legs | RFQs | median price / our fair | median price / independent fair |
|---|---|---|---|
| 2 | 4728 | 1.006 | 1.007 |
| 3 | 2227 | 1.009 | 1.009 |
| 4-5 | 2478 | 1.020 | 1.020 |
| 6-8 | 1462 | 1.057 | 1.057 |
| 9+ | 997 | 1.168 | 1.170 |

![pricing check](pricing_check.png)


Same-game combos (1581): median price / our fair 1.048, price / independent fair 1.053. Mean absolute log error: ours 0.208, independent 0.282.

## Calibration on settled combos

Every traded RFQ whose combo has settled (ours or another maker's), scored against the outcome. 'fair' is our dependence-aware fair value at the RFQ time, 'indep' multiplies the leg prices. Lower log loss / Brier is better.

| combos | n | combo win rate | mean fair | mean indep | log loss fair | log loss indep | Brier fair | Brier indep |
|---|---|---|---|---|---|---|---|---|
| all | 8,744 | 0.220 | 0.240 | 0.240 | 0.4305 | 0.4305 | 0.1404 | 0.1403 |
| same-game | 1,162 | 0.287 | 0.273 | 0.271 | 0.4907 | 0.4908 | 0.1659 | 0.1653 |
| multi-game | 7,582 | 0.210 | 0.235 | 0.235 | 0.4213 | 0.4213 | 0.1365 | 0.1365 |

## Sensitivity to correlation

Same replay with every fitted same-game correlation multiplied by a scale (0 = independence, 1 = fitted). Pricing gap = mean |log(executed price / our fair)| on same-game RFQs that traded (how far we are from where the market cleared). Same-game log loss = calibration of our fair on settled same-game combos.

| rho scale | quote rate | fills | notional $ | expected P&L $ | realized P&L $ | settled | max downswing $ | same-game pricing gap (n) | same-game log loss (n) |
|---|---|---|---|---|---|---|---|---|---|
| 0 | 44.2% | 698 | 12,188 | 1,801.40 | -2,369.04 | 416 | 2,902.00 | 0.281 (1581) | 0.4906 (1162) |
| 0.5 | 44.6% | 700 | 12,075 | 1,796.21 | -1,557.26 | 422 | 2,345.36 | 0.245 (1581) | 0.4895 (1162) |
| 1 | 44.7% | 638 | 10,857 | 1,614.78 | -2,101.16 | 376 | 2,661.07 | 0.208 (1581) | 0.4907 (1162) |
| 1.5 | 44.8% | 461 | 9,205 | 1,362.47 | -1,910.29 | 290 | 2,803.05 | 0.171 (1581) | 0.4943 (1162) |

## What the design choices do

Same replay (fitted correlations) with one choice switched off. 'inventory controls off': every limit, widening, skew and the drawdown stop removed. 'also quote games in play': quote legs whose game has started, using the same once-a-minute leg prices.

| | base | inventory controls off | also quote games in play |
|---|---|---|---|
| fills | 638 | 1,407 | 1,483 |
| notional filled $ | 10,857 | 58,181 | 43,656 |
| expected P&L $ | 1,614.78 | 6,780.93 | 5,804.83 |
| realized P&L $ (settled) | -2,101.16 | 441.99 | 5,042.47 |
| open MTM $ | 235.52 | 1,644.85 | -5,202.92 |
| max downswing $ | 2,661.07 | 37,029.95 | 6,387.51 |
| max collateral at risk $ | 24,735 | 281,620 | 32,570 |
| max single-game exposure $ | 2,019 | 71,303 | 5,143 |
| max market delta $/1.00 | 898 | 10,426 | 4,270 |
| end book VaR 99% (model) $ | 2,618 | 22,145 | 8,825 |
| end book CVaR 99% (model) $ | 2,981 | 28,530 | 9,112 |

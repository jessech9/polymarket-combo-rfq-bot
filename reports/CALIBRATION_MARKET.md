# Our fair vs the market's executed price (16,504 settled pre-game parlay trades, market-wide)

| window | trades | our fair (mean) | executed price (mean) | actual hit rate | Brier, our fair | Brier, executed price |
|---|---|---|---|---|---|---|
| all | 16,504 | 22.5% | 22.8% | 19.6% | 0.1297 | 0.1293 |
| dev | 7,635 | 21.1% | 21.5% | 17.7% | 0.1216 | 0.1214 |
| test | 8,869 | 23.6% | 24.0% | 21.1% | 0.1367 | 0.1361 |

Where the market's executed price disagreed with our fair, who was right?

| executed price vs our fair | trades | our fair | executed price | actual hit rate |
|---|---|---|---|---|
| more than 10% below | 446 | 22.4% | 17.7% | 18.8% |
| 0-10% below | 2,807 | 32.2% | 31.7% | 25.2% |
| 0-10% above | 10,580 | 23.5% | 23.9% | 20.4% |
| 10-25% above | 1,427 | 11.3% | 13.0% | 13.2% |
| 25-50% above | 705 | 5.5% | 7.4% | 8.4% |
| more than 50% above | 539 | 2.9% | 5.9% | 5.4% |

Logistic regression of 'parlay hit' on both (standard errors clustered by combo):

| | coefficient | std. error |
|---|---|---|
| const | -0.30 | 0.06 |
| logit(our fair) | -0.32 | 0.26 |
| logit(executed price) | 1.27 | 0.27 |

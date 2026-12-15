# Polymarket Combo RFQ paper-trading bot

A paper-trading market maker for Polymarket Combos (parlays). It listens to the live combo RFQ feed, prices every
request with a dependence-aware model, manages inventory against $50,000 of capital, and is evaluated by replaying
the recorded feed without future information. It never sends a quote to Polymarket.

**Result in one paragraph.** The frozen bot (v1) lost $3,041 on its pre-registered 52-hour test (638 fills) against
+$1,587 expected. The cause is adverse selection: the pricer matches the market on average, but where it disagrees
with the market the market is right, and those are the trades the bot wins (sold parlays hit 28.5% vs 17.1% priced).
Three fixes were frozen before a new 50-hour window was recorded; on that unseen data the best one (v2b: no repeat
fills, no sales of parlays priced 8-25%) halved the loss but did not make money. Details, diagnosis and next steps:
**[WRITEUP.pdf](WRITEUP.pdf)** (LaTeX source: [WRITEUP.tex](WRITEUP.tex)).

| version, new window (unseen by all) | settled + open at fair |
|---|---|
| v1 (control) | -$4,685 |
| v2: no repeat fills | -$4,476 |
| **v2b: v2 + no sales at 8-25%** | **-$2,439** |
| v2i: v2 + in-play games | -$5,903 |

Key files: [WRITEUP.pdf](WRITEUP.pdf) (methods, results, diagnosis), [FREEZE_V2.md](FREEZE_V2.md) (pre-registration
timeline and code fingerprints), [reports/RESULTS_ALL.md](reports/RESULTS_ALL.md) (every version on every window),
[reports/CALIBRATION_MARKET.md](reports/CALIBRATION_MARKET.md) (our fair vs the market on 16,504 trades),
[reports/REPORT_RESULTS.md](reports/REPORT_RESULTS.md) (v1 funnel, exposure, charts).

## Layout

| file | role |
|---|---|
| `rfqbot/listener.py` | RFQ WebSocket listener: raw storage, reconnect with backoff, watchdog, connection log |
| `rfqbot/marketdata.py` | point-in-time leg prices: maps each new leg to its market (Gamma), prices it on the CLOB, snapshots every minute |
| `rfqbot/store.py` | raw messages to normalized parquet tables (requests with draft sessions and revisions, trades, unmet demand, prices, markets) |
| `rfqbot/settle.py` | market resolutions (settlements) from Gamma |
| `rfqbot/legs.py` | parses a market into pricing features (game, family, team side, over/under, player, line, exclusive group, exact score) |
| `rfqbot/corr.py` | Gaussian-copula dependence model: pair classification, exact bivariate normal, n-leg joint probability |
| `rfqbot/corrdata.py`, `rfqbot/fitcorr.py` | history of resolved games with pre-game prices, and the maximum-likelihood fit of same-game correlations |
| `rfqbot/pricing.py` | combo fair value (exact structural relations + copula) and the quote with itemized adjustments |
| `rfqbot/risk.py` | inventory and risk: pending and executed exposure by market, game, and portfolio; widen, skew, reduce, reject |
| `rfqbot/bot.py` | the quoting bot (shared by replay and live paper mode) and the RFQ lifecycle |
| `rfqbot/backtest.py` | event-driven historical replay |
| `rfqbot/report.py` | every metric in the brief, calibration and pricing checks, sensitivity to correlation |
| `rfqbot/paper.py` | the same bot on the live feed (paper fills, settlements, persistent book) |
| `tests/test_core.py` | unit tests for the copula math, structural pricing, risk limits, and settlement P&L |
| `rfqbot/remote.py` | the recorder as run on an always-on server for the test windows |
| `experiments/challenger/` | v2 (`norepeat.py`), v2b (`v2b_shadow.py`), v2i (`v2i_shadow.py`), rejected candidates, scoring (`score_all.py`), market calibration, and the diagnosis of won trades (`quoted_vs_hit.py`, `why_won.py`) |
| `reports/` | generated results tables, correlation fit, figures (`reports/figures/selection.py` makes the write-up's figure) |
| `experiments/markouts/`, `margin_sweep/`, `copula_family/`, `situational_rho/`, `audit/` | development analyses referenced in the write-up |

## Running

Python 3.12 with `websockets pandas pyarrow numpy scipy statsmodels requests matplotlib pytest`.

```bash
# collection (runs indefinitely; raw data goes to data/raw, about 6 GB a day compressed)
python3 -m rfqbot.listener &
python3 -m rfqbot.marketdata &
python3 -m rfqbot.maintain --every 20 &      # normalizes finished hours and refreshes settlements

# correlation history and fit (one-off, ~1 hour of API calls)
python3 -m rfqbot.corrdata --days 35
python3 -m rfqbot.fitcorr

# replay + report (base run, sensitivity runs, report, tests)
./run_all.sh

# frozen v1 on its test window
START=20261210-00 END=20261212-04 ./run_all.sh

# v2 / v2b / v2i and the v1 control on the new window, then score everything at one settlement cutoff
python3 experiments/challenger/norepeat.py   --start 20261212-04 --end 20261214-06 --tag v2_test
python3 experiments/challenger/v2b_shadow.py --start 20261212-04 --end 20261214-06 --tag v2b_test
python3 experiments/challenger/v2i_shadow.py --start 20261212-04 --end 20261214-06 --tag v2i_test
python3 -m rfqbot.backtest --sample 0.005 --start 20261212-04 --end 20261214-06 --tag v1_ctrl
python3 experiments/challenger/score_all.py data/norm/settle/cutoff_20261214-0630.parquet   # the write-up's cutoff

# write-up (LaTeX, compiled with tectonic)
tectonic WRITEUP.tex

# live paper trading
python3 -m rfqbot.paper
```

The recorded data (raw feed ~6 GB/day compressed, normalized parquet, replay outputs) is not in the repository.
The recorder and pipeline above rebuild it; the scripts expect it under `data/raw` and `data/norm`.

No credentials are needed: the quoter gateway broadcasts `RFQ_REQUEST` and `RFQ_TRADE` to unauthenticated
connections. If `POLY_API_KEY`, `POLY_API_SECRET`, `POLY_API_PASSPHRASE`, `POLY_SIGNER`, and `POLY_MAKER` are set, the
listener sends the auth message first (needed only to receive selected-quote messages for a real maker).

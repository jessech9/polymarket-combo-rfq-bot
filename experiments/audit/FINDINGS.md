# Independent code audit (2026-12-09)

A review subagent read the code and checked each finding with a script in this folder (`a1`-`a8`, run with
`PYTHONPATH=.` from the project root), using only the development window (2026-12-08 20:00-22:00 UTC). All ten
findings were confirmed and fixed before any test-window result was looked at; see WRITEUP.pdf section 5 and the
regression tests in tests/test_core.py.

| # | severity | where | problem | fix |
|---|---|---|---|---|
| 1 | critical | risk.py settle | settled position's MTM stayed in the book until the next mark: equity double counted (49,855 vs true 49,925) | subtract the position's last mark at settlement |
| 2 | critical | backtest settle_info / report | combos settle as lost at the first losing leg but as won only when all legs resolve: "settled so far" over-represents the bot's wins | realized P&L and calibration on a cohort chosen by schedule (all games due to finish 6 h before the last settlement check) |
| 3 | major | risk.py assess | "reduces" compared one share's delta with the whole book and then dropped all limits but collateral; also skipped the no-edge check (50,000 shares accepted, delta 49,800 vs 1,500 limit) | sign test only; every limit applies (gross game/combo at 2x); always require edge |
| 4 | major | backtest / risk | RFQs replayed only because they traded entered pending exposure and the acceptance rate (190x too high): leaks which RFQs trade | only the random sample counts, weight 1/sample |
| 5 | major | bot.py on_trade | BUY fills sized from requested notional; executed notional is ~4% smaller | size from t.shares x t.price |
| 6 | major | report correlated_exposure | Monte Carlo let mutually exclusive outcomes co-occur (A win & B win P=0.037) and used entry prices | exclusive groups drawn as one categorical outcome; last prices |
| 7 | minor | state.py leg | empty book (no spread) priced as 50% leg with 1c spread | reject "no two-sided book" |
| 8 | minor | risk.py assess | tiny requests labelled "limit full: market" | "request below minimum size" |
| 9 | minor | bot.py on_trade | last look used receipt time of the trade broadcast (~0.12 s after execution) | use execution time |
| 10 | minor | backtest mark_book | mark multiplied over repeated legs | dedupe legs by (market, side) |

Note: `a8_mc_negrisk.py` reproduces the old pairwise logic and still prints the old numbers; the fixed simulation is
in `rfqbot/report.py` correlated_exposure.

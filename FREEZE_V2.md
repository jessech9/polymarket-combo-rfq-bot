# Bot v2 — frozen 2026-12-12 03:05 UTC

v2 = frozen v1 (rfqbot/*.py + data/corr_table.json, hash 116046433464cc28, unchanged) + one rule:
**no repeat** — once the bot has filled a combo (condition_id), it refuses further requests for that combo.
Code: experiments/challenger/norepeat.py (patches v1 at runtime; rfqbot/ is not edited).

SHA-256 of rfqbot/*.py + data/corr_table.json + experiments/challenger/norepeat.py: **849953c48c3b7013**
(same method as v1: find ... | sort | xargs shasum -a 256 | shasum -a 256 | cut -c1-16). 19 tests pass.

## Why this rule (lessons from v1's test window, Dec 10-12)
- The frozen pricer is calibrated across the whole market (all pre-game parlay trades Dec 8-11: model 20.3%, actual 18.6%),
  but the parlays v1 WINS are the ones every other maker priced above it (winning price / our fair: median +12% to +26%).
  That is the winner's curse.
- Repeats are the worst case: parlays v1 filled 2+ times hit 59% against a modelled 24%. Market-wide, repeated parlays
  are not special, so the problem is v1 being the cheapest quote again and again, not the requesters.
- Post-hoc (designed after seeing these windows, so NOT a test): settled P&L dev +$3 -> +$503; test to Dec 11 21:00
  -$1,024 -> -$333 (as of Dec 12 02:54 UTC).

## Candidates rejected before the freeze (no tuning on the test window)
- Longshot size cap (max loss on a sold combo scaled by fair/0.25): failed its dev check, -$408 vs +$503.
  experiments/challenger/longshot_cap_rejected.py
- Never undercut the last traded price: dev +$107, test no better than v1. experiments/challenger/follow.py

## v2's test
Data recorded strictly after 2026-12-12 03:05 UTC, replayed once with
  python3 experiments/challenger/norepeat.py --start <first full hour after freeze> --end <end> --tag v2_test
The recorder ran unchanged until the end of the new window (2026-12-14 06:00 UTC). v1's official result is unchanged.

## Pre-registered shadow candidate v2b — registered 2026-12-12 03:34 UTC
v2b = v2 + **no sales of combos with fair in [8%, 25%)**. Code: experiments/challenger/v2b_shadow.py.
SHA-256 of rfqbot/*.py + data/corr_table.json + norepeat.py + v2b_shadow.py: **065066a997cfbb47**.
- For: across ~18k settled pre-game market trades (Dec 8-11), the trades a quote at fair x (1+m) would have won lost money
  in every sub-band from 8% to 25%, in both windows, at m = 3% and 6% (6%: -9% to -14% of max loss, clustered t -1.1 to -2.5);
  a higher margin made it worse. Band edges were read off that table, so this is fitted on past data.
- Against: in a replay of the bot itself on dev it did worse (-$762 vs +$503 for v2): the bot's own 15-25% sales were
  profitable there, and the risk room freed went to other losing tickets. Three days of the bot's own fills are dominated
  by a handful of tickets, so neither replay settles it.
- Decision: v2 (no-repeat only) stays the frozen v2. v2b is fixed now and will be evaluated on the SAME post-freeze data
  as v2, both replayed once, both reported. No further changes to either.

### Candidate considered for v2b and rejected (2026-12-12 ~03:55 UTC, before any v2/v2b test data was evaluated)
Learned hit-rate correction (experiments/challenger/correction_model_rejected.py): logistic model of "does the parlay hit"
on the trades a 6%-margin quote would win, using price band, sport, same-game, number of legs, correlation adjustment.
Fit on dev / judged on test: the trades it refused lost -8.1% of max loss vs -14.0% for the plain 8-25% band rule (the band
rule picks the losers better). Fit on test / judged on dev: it failed (refused trades broke even, kept trades lost); the
band rule worked in both directions. Sport coefficients flipped sign between windows, i.e. overfit. **v2b stays as registered.**
Market-wide analysis scripts: experiments/challenger/wouldwin_curve.py, wouldwin_bands.py.

## Pre-registered shadow candidate v2i — registered 2026-12-12 15:27 UTC
v2i = v2 + **quote games already in play** (the replay's existing switch `Params(quote_inplay=True)`, the same one used by
v1's pre-registered 'inplay' variant). Code: experiments/challenger/v2i_shadow.py.
SHA-256 of rfqbot/*.py + data/corr_table.json + norepeat.py + v2i_shadow.py: **857cda017b2415a6**.
- For: on v1's test window the in-play variant's ~1,000 extra live fills made +$6,048 vs +$3,801 expected.
- Against: v1 excluded in-play after one bad dev hour (80 of 83 fills on live Champions League games, +$164 edge at fill,
  -$424 an hour later; leg prices are snapshots up to a minute old). Without its 10 largest wins the test-window
  in-play result was -$1,040, so it is carried by a few tickets.
- Registered AFTER seeing that test-window result, but BEFORE any data from the v2 test window was downloaded or looked at.
- Leg prices are still the recorded snapshots: this tests in-play with slow prices, not with a sharp-book live feed.

## Test window for v2, v2b, v2i (fixed 2026-12-12)
2026-12-12 04:00 UTC to 2026-12-14 06:00 UTC (end of Sunday US Central; shortened from ~Dec 15 to meet the reply
deadline). Each replayed once on that window, all three reported:
  python3 experiments/challenger/norepeat.py  --start 20261212-04 --end 20261214-06 --tag v2_test
  python3 experiments/challenger/v2b_shadow.py --start 20261212-04 --end 20261214-06 --tag v2b_test
  python3 experiments/challenger/v2i_shadow.py --start 20261212-04 --end 20261214-06 --tag v2i_test
  python3 -m rfqbot.backtest --sample 0.005 --start 20261212-04 --end 20261214-06 --tag v1_ctrl   # control (added 2026-12-12 17:35 UTC)
v1 (frozen, hash 116046433464cc28) is replayed on the same window as the control, so all four are compared on data none
of them was built on. All four are scored at the same settlement cutoff (one settle run, then all four read), with open
tickets marked at our fair. Every version is also reported on the dev and v1-test windows, labelled in-sample.

## How the new window was run (2026-12-14)
- Window closed 06:00 UTC; the recorded hours 2026-12-12 04 to 2026-12-14 05 were downloaded at ~06:05 UTC. No data
  from the window had been downloaded or replayed before that.
- Fingerprints re-checked before the runs, all matching:
    v1:  find rfqbot data/corr_table.json -type f \( -name "*.py" -o -name "*.json" \) | sort | xargs shasum -a 256 | shasum -a 256 | cut -c1-16
    v2:  same, adding experiments/challenger/norepeat.py to the find (sorted)
    v2b: same, adding norepeat.py and v2b_shadow.py to the find (sorted)
    v2i: (find rfqbot data/corr_table.json -type f \( -name "*.py" -o -name "*.json" \) | sort; echo experiments/challenger/norepeat.py;
          echo experiments/challenger/v2i_shadow.py) | xargs shasum -a 256 | shasum -a 256 | cut -c1-16   (files appended unsorted)
- Each version replayed once with the commands above (tags v1_ctrl, v2_test, v2b_test, v2i_test), then one settlement
  check and one scoring pass for all four: experiments/challenger/score_all.py -> reports/RESULTS_ALL.md.
- Result (settled + open at fair): v1 -$4,685, v2 -$4,476, v2b -$2,439, v2i -$5,903. See WRITEUP.pdf section 6.

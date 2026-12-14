# Combo RFQ paper-trading bot: write-up

## Summary

**What I built.** A paper-trading market maker for Polymarket combo (parlay) RFQs: a recorder for the live RFQ feed
(66 million requests over the test, recorded on an always-on server), a pricer (leg midpoints joined by a Gaussian
copula with same-game correlations fitted on 35 days of resolved games), a risk manager (per-combo, per-game,
per-market and portfolio limits; widen, skew, reduce, reject; last look), and a replay engine that re-runs the bot
on the recorded feed with no future information. It never sends a quote.

**Result: the frozen bot lost money.** On its pre-registered test (Dec 10 00:00 to Dec 12 04:00 UTC) v1 made 638
fills and lost **$3,041** settled (630 of 638 settled), -6% of $50,000, against **+$1,587** of edge the model expected
on the same fills. The loss is concentrated: the 10 worst fills lost $4,173; without the 10 best and 10 worst, v1
still loses $476.

**Why: winner's curse / adverse selection, measured directly.**

- On parlays v1 *sold*, the model priced a 17.1% hit rate; **28.5% hit**. That gap is the whole loss.
- The model is not miscalibrated in general. On all 16,504 settled pre-game parlay trades on Polymarket (not just
  ours), our fair averaged 22.5%, the executed price 22.8%, the actual hit rate 19.6%, and the two have the same
  accuracy (Brier 0.1297 vs 0.1293). But **where our fair and the market disagree, the market is right**: once the
  executed price is known, our fair adds nothing (logistic coefficient -0.32 +/- 0.26 vs 1.27 +/- 0.27). The bot wins
  exactly those trades, because it is the cheapest seller there.
- Combos the bot filled twice or more hit 59% against 24% priced: repeat requests from many accounts within minutes,
  i.e. informed flow being copied.

**What I changed, and how it did on data none of the versions had seen.** Three candidates were frozen with code
fingerprints before a new 50-hour window (Dec 12 04:00 to Dec 14 06:00 UTC) was recorded, then replayed once each,
with v1 as the control:

| version (new window, clean) | rule added to v1 | fills | settled + open | vs v1 |
|---|---|---|---|---|
| v1 | (control) | 911 | -$4,685 | |
| v2 | refuse a combo we have already filled | 625 | -$4,476 | +4% |
| **v2b** | v2 + never sell combos priced 8-25% | 538 | **-$2,439** | **+48%** |
| v2i | v2 + quote games already in play | 1,526 | -$5,903 | -26% |

v2b halved the loss and was the best version on all the post-freeze evidence, but **no version made money**. Sold
parlays still hit 4 to 9 points more often than priced. In-play quoting, which looked like +$6,000 mid-test, is the
worst version once everything settles: minute-old leg prices get picked off in live games.

**What I would do next** (section 10): price off the market's information, not just leg midpoints (blend toward
recent executed prices on similar combos; de-vigged sharp-book lines, which these markets already carry OpticOdds
IDs for); a hit-rate correction by bucket once there are weeks of fills; smaller size on long shots, where the tail
losses are; and hedging. On a venue with fewer competing makers than Polymarket, such as Totalis, the winner's curse
is milder and widening beats refusing (section 9).

## 1. Data: what the feed looks like

The quoter gateway (`wss://combos-rfq-gateway-quoter.polymarket.com/ws/rfq`) broadcasts every `RFQ_REQUEST` and every
executed `RFQ_TRADE` to any connection, authenticated or not, plus an undocumented `RFQ_UNMET_DEMAND_SUMMARY` every
30 s (RFQs that got no fill, with reason `NO_QUOTES` or `SIZE_TOO_LARGE`). So a real dataset could be collected
instead of a synthetic one. Some facts from the first hours that shaped the design:

- **Volume.** About 400 RFQ messages a second (~35 million a day). Most are re-sends: while a user has a slip open,
  the app re-requests the same combo about once a second, and each re-send gets a new `rfq_id`.
- **Executions are rare.** About 20 RFQs trade per minute (~0.1% of messages). Request-to-trade-broadcast lag is
  8 to 16 s, consistent with the 10 s acceptance window.
- **Shape.** 75% BUY (sized in notional), 25% SELL (sized in shares); only the YES side is requested. Two-leg combos
  are two thirds of RFQs; there is a long tail up to 15+ legs. 99.9% of combo-enabled markets are sports (soccer,
  NFL, NBA, NHL, tennis, esports). About 7% of RFQs have two or more legs from the same game.
- **Position IDs are not always CLOB token IDs.** Each leg has to be mapped through Gamma (`/markets/keyset`) to its
  market and CLOB token before it can be priced.

## 2. Listener and storage (`listener.py`, `marketdata.py`, `store.py`, `settle.py`)

- **Raw first.** Every frame is written untouched with the local receive time and a connection id to hourly gzip
  JSONL files (one file per process start, so a killed writer can never corrupt data appended later). Everything
  downstream is rebuilt from raw, so a parsing bug never loses data.
- **Reconnects.** Exponential backoff with jitter (1 s to 60 s, reset after a healthy minute), a watchdog that drops
  a connection silent for 120 s, and a connection log (open / close / drop) so the backtest knows the blind periods.
  Trade broadcasts can be replayed after a reconnect; normalization deduplicates by `rfq_id`.
- **Point-in-time leg prices.** A second process maps each new leg to its market (Gamma, 50 IDs per call), prices
  it immediately on the CLOB (`/midpoints` and `/spreads`, 500 tokens per call), and then snapshots every market
  requested in the last hour once a minute (about 12,000 markets per snapshot). This is what makes a replay without
  lookahead possible: each RFQ is priced from the last snapshot strictly before it.
- **Normalized tables** (parquet, hourly): requests (with draft sessions and revisions), trades, unmet demand, errors,
  price snapshots, markets with parsed features, connections, settlements.
- **Lifecycle coverage.** RFQs, legs, timestamps: from `RFQ_REQUEST`. Draft quote revisions: on the requester side, a
  session is the same requester, combo, and direction with no gap over 60 s, and a revision is a size change inside
  it; on our side, every re-send is re-priced, so one session has many quote revisions. Cancellations: our quotes are
  cancelled at last look when the fair moves through our price (the requester's cancellations are not broadcast).
  Expirations: an RFQ whose window closes with no trade. Executions: `RFQ_TRADE`. Settlements: market resolutions
  from Gamma (`closedTime`, `outcomePrices`), applied at the resolution time.

## 3. Pricing and correlation (`legs.py`, `corr.py`, `pricing.py`, `fitcorr.py`)

**Leg fair value.** The CLOB midpoint from the latest snapshot before the RFQ. A NO-side leg is 1 minus the
midpoint. Legs are rejected if the snapshot is older than 3 minutes, the book is one-sided, or the spread is wider
than 10 cents (the midpoint is not a usable estimate then).

**Dependence model.** A Gaussian copula: leg *i* is the event Z_i <= Phi^-1(p_i), with Z multivariate normal with
correlation matrix R. The marginals are exactly the market prices and R carries the dependence. R is filled pair by
pair:

1. **Different games: independent (rho = 0).** Tested, not assumed: fitting the same model to pairs of markets from
   different games of the same league and day gives rho = CROSS_RHO.
2. **Exact relations in a game, handled before the copula:** duplicate legs; both sides of one market (impossible);
   mutually exclusive outcomes in a neg-risk group (two YES legs impossible; YES + NO means the NO is implied; several
   NO legs combine exactly as 1 - sum of the YES prices); soccer exact score against any leg the final score decides
   (moneyline, draw, totals, both teams to score, spreads, team totals); nested lines of the same quantity (Over 2.5
   and Over 3.5, the same handicap market at two lines, one player's stat at two lines), treated as comonotone.
3. **Statistical relations in a game: rho by pair class, estimated from history.** Each pair is classified by what
   the legs are about and which way they point (team side, over/under), so one fitted rho per class applies with the
   correct sign. For example, "team A wins" and "Over 2.5" is class `side_total_fav` or `side_total_dog` depending on
   whether team A is the favourite, with the sign flipped for Under.
4. **Pairs that cannot be oriented** (a player prop with a moneyline: the player's team is not in the metadata):
   rho = 0, but the quote is charged for a +/-0.15 uncertainty band.

**How the correlations are estimated.** From 35 days of resolved games on Polymarket (NBA, NHL, NFL, soccer,
esports, tennis): for every market, the last CLOB price between 6 hours and 2 minutes before the start, and the
outcome. Every same-game pair is classified exactly as the live pricer does. For each class, rho maximizes the
likelihood of the observed outcome cells (P11 = Phi2(z1, z2; s*rho), P10, P01, P00 from the marginals). The
standard error comes from a cluster bootstrap over games (200 draws). Table: [reports/corr_fit.md](reports/corr_fit.md).
Because the pre-game prices are used as the marginals, rho only captures dependence the prices do not already contain.

**Combo fair.** The product over games of each game's block value (exact relations, then the copula: closed form
for two legs via Owen's T, Genz's algorithm for three or more). The same calculation at the low and high ends of the
rho bands gives a model-uncertainty range.

**Quote.** Fair plus (requester BUY) or minus (requester SELL) a sum of itemized adjustments, each logged with a
reason:

| adjustment | rule | why |
|---|---|---|
| base edge | 3% of fair, at least 0.2 cents | compensation for providing liquidity |
| leg spreads | 50% of each leg's half-spread x dF/dp_i (= F/p_i) | the cost of hedging the legs on the CLOB |
| correlation uncertainty | 50% of the fair range from the rho bands | we are paid for what we cannot estimate |
| leg count | 0.5% of fair per leg beyond two | more legs, more ways to be picked off |
| size | 1% of fair per $1,000 of max loss | larger tickets carry more information |
| stale data | 0.2% of fair per minute of leg-price age | old prices are less reliable |
| inventory widen / skew | from the risk manager (section 4) | inventory control |

All parameters were set before any backtest P&L was looked at, and were not tuned on it. The only data used to set
them was the distribution of executed prices relative to the leg-implied fair (median 1.6% above it for 2 legs, 7%
for 3 to 5, 14% for 6 to 8), to make sure the quotes are in a competitive range.

**Challenger models, tested on held-out history (before any backtest data).** The pooled Gaussian copula was
compared with alternatives by held-out log-likelihood of observed pair outcomes (time-blocked cross-validation, 90%
intervals from resampling games; details in `experiments/` and `reports/corr_validation.md`). None was adopted:

| challenger | vs pooled Gaussian (x1000 nats per pair) | finding |
|---|---|---|
| independence | -13 to -19 | modelling same-game dependence clearly matters |
| rho per sport | -1.1 to +0.7 (unstable sign) | wins in esports/tennis/hockey, loses in basketball |
| rho from pre-game features (favourite strength, line level) | +0.1 [-1.1, +1.1] | features carry little signal |
| per-team rho, shrunk toward the class (empirical Bayes) | +0.3 [-0.3, +0.9] | median team has 1 game in the history; shrinkage leaves tiny effects |
| per-team rho, unpooled | -13.2 | noise: no (class, team) cell has 30 games |
| Student-t copula (tail dependence), df fitted | +0.03 [-0.09, +0.17] | no symmetric tail dependence in pairs |
| Frank / survival Clayton copulas | -0.8 / -1.8 | worse |
| soccer goals model (independent Poisson goals -> game-specific rho) | -73 [-85, -60] | misses common game tempo (team totals move together) and overstates within-team links |

Two leads for later: split the side_side class by market-family pair (moneyline x spread is near-deterministic,
first half x full game is loose), and a goals model with a shared tempo component. The frozen table also held up when
the soccer history grew from one week to a month: refitted values moved by at most ~0.07 (side x total, underdog: +0.08 -> +0.15).

## 4. Inventory and risk (`risk.py`)

Capital $50,000. Tracked continuously:

- **Executed exposure:** each fill is a position (short YES when the requester buys). Max loss per position is the
  collateral locked: (1 - price) x shares short, price x shares long.
- **Pending exposure:** every live quote until its acceptance window closes, gross per game and in total. For limits
  it is counted at the observed acceptance rate (fills / quotes), times a burst factor of 20 per game, because
  thousands of quotes are live at once but acceptances cluster when news hits a game.
- **By market (leg):** dollar delta, the change in book value for a +1.00 move in the market's YES probability
  (dF/dp_i = F/p_i per combo share, sign flipped for NO legs).
- **By event (game):** gross max loss of every position with a leg in the game. The game is the unit of correlated
  risk, because same-game legs move together.
- **Portfolio:** collateral used, equity (cash + mark to market), drawdown, and a Monte Carlo loss distribution that
  uses the pricing copula (correlated legs within a game) against an all-independent version. The gap between the
  two is the correlated exposure.

Limits (fractions of equity): collateral 60%, one game 4%, one market 3% of equity per 1.00 of probability, one combo
1%, expected pending per game 2%. How quotes respond:

- **reject** when a limit is already full and the trade adds to it, or past a 20% drawdown from peak;
- **reduce** the quoted size to the largest size that keeps every limit (a partial quote);
- **widen** the edge by x(1 + 1.5 u^2), u = the highest post-trade utilization, plus a linear widening from 10% to
  20% drawdown;
- **skew** the price by up to 5% of fair against existing exposure on the same markets (more expensive to add, up to
  2% cheaper to reduce). Trades that reduce exposure on every market they touch are exempt from the per-game and
  per-market limits.

## 5. Backtest (`backtest.py`, `report.py`)

**No future information.** Events are processed in time order: price snapshots, RFQs, trade broadcasts, settlements
at their resolution time, an hourly mark. Each decision sees only snapshots with an earlier timestamp. Leg metadata
is descriptive only (teams, line, type). The correlation table is fitted on games that finished before the feed was
recorded.

**Fill model.** If an RFQ traded and our quote was at least as good for the requester as the executed price, we
assume the requester would have taken ours (at our price, up to our size). Before confirming, last look re-prices the
combo with the latest snapshot and declines if the fair moved through our price. An RFQ that did not trade is assumed
not to fill. This is conservative: it does not credit us with fills on RFQs nobody filled (some of which got no
quotes at all, per the unmet-demand messages).

**Sampling.** Every RFQ that traded is replayed (only those can fill). Of the others, a fixed sample chosen by a hash
of the `rfq_id` (independent of outcomes) is replayed to measure quote and reject rates; report counts are weighted
back up (weight 1 for traded RFQs, 1/sample for the rest). RFQ-received totals are exact.

**Settlement.** A combo is lost at the first losing leg's resolution, won when the last leg resolves in its favour,
and void (refunded) if a leg is voided. Unresolved positions are marked to market: entry fair x the change in leg
prices, with resolved legs at 0 or 1. The open book is marked every 5 minutes of replay time; max downswing and
upswing are measured on that curve.

**Frozen before the test (written 2026-12-08, ~23:00 UTC).** All pricing and risk parameters, the correlation table
(`data/corr_table.json`, fitted on games that started before 2026-12-08 20:00 UTC) and the code are fixed from here.

- Development window: 2026-12-08 20:00-22:00 UTC. This is the data I looked at while building. One rule was added
  because of it: **legs whose game has already started are not quoted.** In the first replayed hour, 80 of 83 fills
  were on Champions League games in progress; they carried +$164 of edge at fill and were -$424 an hour later. Leg
  prices are snapshots up to a minute old, while in-play prices move in seconds, so the requesters who accepted were
  the ones who knew the price had moved. Development results are reported separately and labelled.
- Test window: 2026-12-08 22:00 UTC to 2026-12-12 00:00 UTC. The headline results come only from here, run once,
  with nothing changed after seeing them. The variants (correlation x0/0.5/1.5, controls off, in-play on) are fixed in
  advance too.
- Settlement: positions from the test window keep settling until the report is run (no new RFQs after the cutoff).

**Amendment (2026-12-09 ~04:00 UTC, before any result after 2026-12-08 22:00 UTC was computed or looked at).** Two
hours of development data were too few to find problems before the test, so the split moved forward:

- Development window: 2026-12-08 20:00 UTC to 2026-12-10 00:00 UTC (~28 h). Used to find and fix problems;
  parameters and code are frozen again before any data from 2026-12-10 is replayed, with the changes listed here.
- Test window: 2026-12-10 00:00 UTC to 2026-12-13 00:00 UTC (72 h), run once as above. The recorder runs on an
  always-on server (`rfqbot/remote.py`) so the window has no laptop gaps.

**Development review (2026-12-09, dev data 2026-12-08 20:00 to 2026-12-09 04:00 UTC).** Three questions, each
answered on market-wide data (every executed RFQ, whoever filled it), not on the bot's own P&L. Code:
`experiments/markouts/`, `experiments/margin_sweep/`.

1. *Do some requesters carry information?* Markouts (maker gain after 1, 5, 30 minutes and at settlement) on 3,770
   executed RFQs. An empirical Bayes model of each requester's 30-minute markout puts the between-requester variance
   at zero, and first-half estimates do not rank second-half markouts. Median requester has one trade. **No
   requester-based pricing.**
2. *Are leg prices biased?* Pre-game, requesters won 7.5 points more often than our fair implied. Per distinct
   market, though, the legs they picked were calibrated (price 0.69, won 0.67): the gap is many trades piling on a
   few NBA favourites that won on one night. On every liquid pre-game mid recorded (1,062 markets, spread <= 10c),
   favourites win at their price (+0.1 points, 90% CI -1.2 to +3.0). The 35-day history shows a favourite-longshot
   bias, but it comes from stale price-history points the bot would reject. **No leg recalibration.**
3. *Is the margin right?* From the winning prices, a flat margin of r x fair would have won the share of trades whose
   winner charged at least r. P&L 30 minutes after fill is negative below ~3% (adverse selection exceeds the
   edge) and about break-even from 3-4% up. **Base edge stays 3%.** The bot's median quoted margin was 8.5%, inflated
   by a bug, fixed below.

One change, a bug fix: the inventory widening counted the incoming ticket against its own $500 per-combo limit, so
any request big enough to be size-capped was quoted at 2.5x edge on an empty book (the size item already charges
for ticket size). The combo limit stays a hard cap; it only widens when we already hold that combo. Regression test
added. Effect on the dev window: fills 120 -> 121, premium $1,547 -> $2,069, edge at fill $214 -> $232.

**Final development review (2026-12-09 22:40 UTC, full dev window 2026-12-08 20:00 to 2026-12-09 22:00 UTC).** The
same three checks on 13,673 executed RFQs, plus one question raised by the bot's own results. No parameter changed;
the bot is frozen as of this entry (19 tests pass; SHA-256 of rfqbot/*.py + data/corr_table.json: 116046433464cc28).

- Margin: P&L 30 minutes after fill now turns positive from ~6% rather than 3-4%, while settlement P&L of the same
  flat-margin policies is positive at every margin. The two disagree and both intervals are wide; the bot's quoted
  margins (median well above 6%) sit where both are non-negative. **Base edge stays 3%.**
- Requesters: between-requester variance still estimated at zero. **No requester-based pricing.**
- The bot's dev result: 293 fills, edge at fill +$640, P&L 30 minutes after fill +$404 (274 fills re-priced),
  equity $49,439 at 22:00 UTC (realized +$193, open positions marked at -$768, mostly games in progress).
- *Esports* (the bot's worst sport: 20 settled fills, -$410 against +$55 of edge; market-wide pre-game esports
  makers -10.3 +/- 4.0 c/share at settlement, n = 169, error not clustered by game). Checked on leg quality, not P&L:
  pre-game esports mids are calibrated (42 markets, 22 games: won 0.619 vs price 0.644, 90% CI -0.141 to +0.089);
  their spreads match other sports (median 1c, 90th percentile 2c); and all 20 settled esports fills were
  cross-game, so the correlation model plays no part in them. The two largest losses (-$261, -$260) are single
  2-leg parlays that hit. Market-wide 30-minute markouts on esports are positive (+0.34 c). Picking the worst of
  seven sports after the fact, with ~20 games behind it, is not evidence of a pricing error. **No esports-specific
  rule.** Lead for later: the by-sport correlation fit gives esports winner x total-maps rho of -0.37 (favourite)
  and -0.19 (underdog), against +0.005 / +0.08 pooled (a favourite winning 2-0 plays fewer maps). It was rejected
  with the other by-sport fits before the recording (unstable across folds) and stays out of the frozen bot.

**Interim looks (2026-12-10 to 2026-12-12).** The frozen bot was replayed on partial test data several times (tags
`peek` to `peek6`) to watch progress. Nothing in v1 was changed after any of them.

**Test window shortened (decided 2026-12-12, after the interim looks).** To reply within the deadline, the test window
ends 2026-12-12 04:00 UTC instead of 2026-12-13 00:00 UTC (52 hours instead of 72). This was decided after seeing
interim results, so it is disclosed here; the bot was not changed. Final v1 run: `START=20261210-00 END=20261212-04
./run_all.sh` (fingerprint re-checked: 116046433464cc28).

**Bug fixes from an independent code audit (2026-12-09 ~01:30 UTC, before any test-window result was looked at).**
These are correctness fixes, not parameter changes; each has a regression test in `tests/test_core.py`.

1. Settling a position left its mark-to-market in the book until the next mark, so equity counted it twice for up
   to 5 minutes (wrong swings and drawdown). Now removed at settlement.
2. Realized P&L was reported on "fills settled so far". A combo is settled as lost when its first leg loses but needs
   every leg to be settled as won, so that sample over-represents the bot's wins (it is usually the seller). Realized
   P&L and calibration now use a cohort chosen by schedule: fills whose games were all due to finish 6 h before the
   last settlement check, whatever the outcome.
3. "Risk-reducing" trades compared one share's delta with the whole book and then skipped every limit except
   collateral, so a large "reducing" trade could overshoot far past the opposite limit; they also skipped the
   no-edge check. Now every limit applies (gross game and combo limits at 2x, since offsetting positions add gross
   max loss) and every quote must have positive edge.
4. In the replay, RFQs that are replayed only because they traded were also counted in pending exposure and the
   acceptance rate, telling the risk book which RFQs would trade (190x acceptance rate). Now only the random sample
   counts, weighted 1/sample.
5. Requester-BUY fills were sized from the requested notional; now from the executed notional (about 4% smaller).
6. The end-of-book loss simulation let mutually exclusive outcomes happen together and used entry prices; it now draws
   each exclusive group as one outcome and uses the last prices.
7. Minor: an empty order book was priced as a 50% leg (now rejected), tiny requests were labelled as a full limit,
   last look now uses the execution time, and the mark counts a repeated leg once.

## 6. Results

All numbers below are from one settlement check (2026-12-14 06:30 UTC). Settled P&L counts fills whose combo has
resolved; open fills are valued at our fair. Full tables: [reports/RESULTS_ALL.md](reports/RESULTS_ALL.md) (all
versions, all windows), [reports/REPORT_RESULTS.md](reports/REPORT_RESULTS.md) (v1 funnel, exposure, charts).
Reproduce: `python3 -m rfqbot.settle && python3 experiments/challenger/score_all.py`.

### 6.1 v1 on its test window (Dec 10 00:00 to Dec 12 04:00 UTC): the pre-registered result

| measure | v1 |
|---|---|
| RFQs received | 66,068,038 (most are ~1/s re-sends from open slips) |
| quoted / rejected | 44.7% / 55.3% (in play 70.8% of rejects, leg spread too wide 25.9%) |
| RFQs that traded, that we quoted | 11,347 of 22,905 |
| **fills (we were best and passed last look)** | **638** (5.6% of traded RFQs we quoted) |
| notional filled | $10,857 |
| expected P&L at fill (edge vs our fair) | +$1,615 (all fills) |
| **settled P&L** | **-$3,041** on 630 of 638 fills (expected on those +$1,587) |
| 10 worst fills / without 10 best and 10 worst | -$4,173 / -$476 |
| max downswing (realized + marked) | $2,661 |
| peak collateral at risk / largest game exposure | $24,735 / $2,019 |

Pre-registered variants on the same window (settled P&L):

| variant | fills | settled P&L | expected |
|---|---|---|---|
| correlation x0 (independent legs) | 698 | -$4,241 | +$1,775 |
| correlation x0.5 | 700 | -$3,090 | +$1,770 |
| **correlation x1 (v1)** | 638 | **-$3,041** | +$1,587 |
| correlation x1.5 | 461 | -$2,431 | +$1,334 |
| risk controls off | 1,407 | -$3,005 | +$6,730 |
| in-play games quoted | 1,483 | -$3,463 | +$5,771 |

Every variant loses, so the loss is not a correlation-tuning problem, and turning risk limits off or quoting live
games makes it larger once settled. (Mid-test, before the large tickets settled, "risk controls off" showed +$5,075
and "in play" +$4,101. Both reversed. Two days of P&L on this book swings by $500 per long shot.)

### 6.2 All versions on all windows (settled + open at fair)

| version | dev (Dec 8-10) | v1 test (Dec 10-12) | **new window (Dec 12-14)** | all three |
|---|---|---|---|---|
| clean for | none | v1 only | **all four** | |
| v1 | -$499 | **-$3,013** | **-$4,685** | -$8,197 |
| v2 (no repeats) | -$13 | -$1,584 | -$4,476 | -$6,073 |
| v2b (+ no sales at 8-25%) | -$1,029 | -$782 | **-$2,439** | **-$4,250** |
| v2i (+ in play) | -$3,359 | -$1,990 | -$5,903 | -$11,252 |

Sold parlays, priced vs actual hit rate:

| version | dev | v1 test | new window |
|---|---|---|---|
| v1 | 14.3% vs 24.1% | 17.1% vs 28.5% | 18.7% vs 22.7% |
| v2 | 13.5% vs 20.5% | 16.8% vs 24.8% | 18.1% vs 23.0% |
| v2b | 14.0% vs 16.1% | 17.8% vs 20.5% | 20.2% vs 24.3% |
| v2i | 17.8% vs 24.1% | 20.8% vs 28.5% | 21.7% vs 30.6% |

Reading it honestly:

- **v2b is the best version on the clean window** (loss -48% vs v1) and on the trimmed P&L (-$662 vs -$1,707), and
  had the smallest pricing gap on the two windows it was built on. It is the version I would carry forward.
- **v2 barely helps out of sample** (+4% vs v1). Its large in-sample improvement did not hold.
- **v2i is clearly worse.** In play is where the volume is, but with leg prices up to a minute old it is picked off.
- **None makes money.** The pricing gap shrank but did not close, and P&L is dominated by a few near-cap long shots.
- Five candidates were compared on one 50-hour window, and a handful of tickets move each by ~$500, so only large
  differences (v2b vs v1, v2i vs v1) are evidence. v2 vs v1 is noise.

## 7. Diagnosis: why the bot loses

**It is a seller of long shots, which is fine only if the hit rate is right.** 481 of v1's 630 settled test fills
were sales (the requester bought the parlay). The median win was $7 and the median loss $11, and the 10 largest
losses alone (-$4,173) cancelled two thirds of all the wins (+$6,387). At the priced 17% hit rate the small wins pay
for the large losses; at the realized 28.5% they do not.

**The pricer is calibrated on average and wrong exactly where we trade (winner's curse).** On every settled pre-game
parlay trade on Polymarket (16,504 trades, Dec 8 to Dec 11, requester buying; [reports/CALIBRATION_MARKET.md](reports/CALIBRATION_MARKET.md)):

| executed price vs our fair | trades | our fair | executed price | actual |
|---|---|---|---|---|
| more than 10% below | 446 | 22.4% | 17.7% | 18.8% |
| 0-10% below | 2,807 | 32.2% | 31.7% | 25.2% |
| 0-10% above | 10,580 | 23.5% | 23.9% | 20.4% |
| 10-25% above | 1,427 | 11.3% | 13.0% | 13.2% |
| 25-50% above | 705 | 5.5% | 7.4% | 8.4% |
| more than 50% above | 539 | 2.9% | 5.9% | 5.4% |

When the winning maker charged well above our fair, the parlay hit at about *their* price, not ours. Those are the
trades the bot wins, because it is the cheapest seller. Our fair and the executed price have the same accuracy
overall (Brier 0.1297 vs 0.1293), but in a regression of the outcome on both, the executed price carries all the
information (coefficient 1.27 +/- 0.27) and ours none (-0.32 +/- 0.26). Every maker's estimate has noise; the auction
selects the trades where ours was too low.

**The same check on the bot's own quotes** ([experiments/challenger/quoted_vs_hit.py](experiments/challenger/quoted_vs_hit.py);
requester buying, resolved combos only, the "all quoted" row uses the random 0.5% sample):

| v1 quotes | test window: n | fair | quote | actual | new window: n | fair | quote | actual |
|---|---|---|---|---|---|---|---|---|
| everything we quoted | 97,957 | 33.3% | 36.2% | 31.7% | 59,786 | 32.0% | 34.8% | 27.9% |
| traded, another maker won | 10,268 | 24.0% | 26.4% | 21.2% | 10,201 | 25.0% | 27.5% | 25.2% |
| traded, we won (fills) | 481 | 17.1% | 19.6% | 28.5% | 476 | 18.7% | 21.7% | 22.7% |

The same model is accurate, or slightly cautious, on everything it quotes and on the trades it lost. It is too cheap
only on the trades it won. The fix has to be about selection, not the model's calibration in general.

**Where the gap on won trades comes from** ([experiments/challenger/why_won.py](experiments/challenger/why_won.py);
957 v1 sold fills, both test windows):

- *Undercutting.* On won fills the executed price (22.8%) was close to the outcome (25.6%); our fair (17.9%) was
  not. The gap grows with how far we undercut: +5.9 points when we were within 5% of the executed price, +12 to +14
  points when we were 30% or more below it.
- *Repeated combos.* On combos trading for the first time, the executed price was right (21.7% vs 22.3% actual).
  Combos that had already traded on Polymarket hit 48-50%, against about 30% at the executed price, so the winning
  maker lost on them too (logit coefficient +0.82, about 2.3 standard errors).
- *The leg prices, not the correlation.* Cross-game parlays, where correlation plays no part and the price is just
  the product of the legs, are as underpriced (+9.4 points) as same-game ones (+6.7). Multi-sport parlays are worst
  (+22 points, 123 fills), as are 2-leg parlays (+14.7, 419 fills) and fairs between 5% and 25%. Long parlays and
  fairs under 5% are fine. Our Polymarket leg mids are less informed than what the winning makers use.

Monte Carlo would not change this: the copula probability is already computed exactly (closed form for 2 legs, Genz
for more), so simulation would return the same number from the same inputs.

**Some flow is informed.** Combos the bot filled twice or more hit 59% against 24% priced. These were the same parlay
requested by many different accounts (113 requesters over 207 such fills, top one 6%), typically within ~11 minutes,
with no move in the leg prices afterwards: a tip being copied, not news the legs had priced in.

**In play, our inputs are stale.** Leg prices are snapshots up to a minute old (rejected only past 3 minutes). A goal
moves a live price 20-40% in seconds, so the requesters who accept are the ones who saw it.

**The risk limits worked; the sizing did not help.** The per-combo cap is 1% of equity (~$500). A few fills per window
exceed it: by a few dollars when equity was above $50,000, and up to $945 for trades that *reduce* exposure on every
leg, which may use 2x the cap. v1's worst new-window ticket was one of those and lost $945. That exemption should go. More broadly, a flat $500 max loss lets the noisiest prices (long shots) carry the largest
tickets relative to their premium.

## 8. What I changed (v2, v2b, v2i) and what I rejected

All changes are patches on top of the frozen v1 (`rfqbot/` is unchanged), in `experiments/challenger/`, each frozen
with a SHA-256 fingerprint before the window it is judged on. Timeline and fingerprints: [FREEZE_V2.md](FREEZE_V2.md).

| version | rule | evidence before freeze | registered (UTC) |
|---|---|---|---|
| v2 | refuse a combo we have already filled (no tunable parameter) | repeat fills: 59% hit vs 24% priced | Dec 12 03:05 |
| v2b | v2 + refuse to sell combos with fair in [8%, 25%) | market-wide: sellers who would have won at fair x (1+m) lost money in every 8-25% sub-band, both windows, m = 3% and 6% | Dec 12 03:34 |
| v2i | v2 + quote games in play | in-play variant +$6,048 vs +$3,801 expected on the v1 test (at the time); -$424 in the first dev hour | Dec 12 15:27 |
| v1 control | unchanged | | Dec 12 17:35 |

Rejected before the new window, each for a stated reason:

- **More margin on long shots.** Market-wide, raising the margin in the 8-25% band made the seller's P&L *worse*:
  the trades a higher price still wins are the more informed ones. With many makers, refusing beats widening.
- **Size cap on long shots** (max loss scaled by fair / 25%): dev -$408 vs +$503 for no-repeat at the time.
- **Never undercut the last executed price on the same combo:** no better than v2 once tickets settled.
- **A learned hit-rate correction** (logistic model on price band, sport, legs, same-game): its sport coefficients
  flipped sign between windows, i.e. two days is too little data to fit it.

## 9. What this means for a venue like Totalis

The winner's curse grows with the number of makers competing for each RFQ: the best of ten noisy quotes is further
from fair than the best of two. On Polymarket, with many makers, the right response in the worst band was to refuse
(v2b). On a venue with fewer makers, the same diagnosis points to **widening** instead: the best quote is less
extreme, so a wider price keeps most of the flow while covering the curse. The tools that transfer directly:
measure realized vs priced hit rate by bucket (sport, legs, same-game, price band) continuously; flag combos
requested by many accounts in a short window; and keep per-ticket max loss small on long shots, where both the noise
and the losses are.

## 10. Limitations and next steps

- **Price off the market's information.** Where our fair and executed prices disagree, the market is right (section
  7). Next: blend our fair toward recent executed prices on similar combos, and price legs off de-vigged sharp-book
  lines instead of Polymarket mids (these markets carry OpticOdds IDs). This is the largest expected improvement.
- **Refuse combos that already traded anywhere on Polymarket,** not only combos we filled (v2's rule). Repeats hit
  about 50% against 30% at the executed price (section 7). Untested.
- **Hit-rate correction by bucket,** fitted on weeks of fills rather than two days (the quick version overfit).
- **Size by uncertainty.** Smaller max loss on long shots and many-leg combos, and remove the 2x cap exemption for
  "reducing" trades. The 10 worst tickets decide the sign of every result here.
- **Hedging is not simulated.** The leg-spread charge prices the cost of hedging on the CLOB, but every combo is held
  to settlement.
- **In play needs fast inputs:** a live sharp-book feed and score events that pull quotes on goals, cards, breaks.
- **The fill model is the largest assumption.** "We win if our price beats the executed price" ignores that a
  requester might have walked away from a worse best price, or taken ours on an RFQ that never traded, and that
  other makers would react to us. Next: a real maker on tiny size to measure true win rates.
- **Short sample.** Three windows of ~2 days; a few tickets move every number by ~$500. Realized minus expected, and
  priced vs actual hit rate, are the more stable measures.
- **Correlation classes are coarse** (one rho per pair class; player props cannot be oriented without roster data).
  Every correlation setting lost on the test, so this is not the binding problem.

"""Historical replay of the recorded RFQ dataset, with no future information.

    python3 -m rfqbot.backtest                       # rho scale 1 (fitted correlations)
    python3 -m rfqbot.backtest --rho-scale 0         # independence, for the sensitivity table
    python3 -m rfqbot.backtest --sample 0.02 --tag base

Event loop, in time order, hour by hour:
  md snapshot   -> MarketState (leg prices at that minute)
  RFQ_REQUEST   -> bot.on_request: price, risk check, quote or reject      (decision uses only data before now)
  RFQ_TRADE     -> bot.on_trade: did our quote win? last look -> fill       (fill model below)
  settlement    -> positions whose legs resolved are paid out at the resolution time (closedTime)
  every hour    -> mark to market, exposure snapshot

Fill model. Polymarket broadcasts every executed RFQ with its accepted price (RFQ_TRADE). If our quote on that RFQ was
at least as good for the requester (BUY: our price <= traded price; SELL: our price >= traded price), we assume the
requester would have taken ours. RFQs that did not trade are assumed not to fill: the requester never accepted any
quote. Both are assumptions; the second is conservative (we do not claim fills on RFQs nobody filled).

Which RFQs are replayed. About 35 million RFQ messages arrive per day, almost all of them repeats from open slips.
Every RFQ that traded is replayed (these are the only ones that can fill). A fixed 2% sample of all other RFQs
(chosen by a hash of rfq_id, so independent of outcomes) is replayed to measure quote and reject rates; counts from
the sample are scaled by 1/sample in the report. RFQs-received totals are exact (counted on the full data).
"""
import argparse, glob, heapq, json, math, pathlib, time
from collections import Counter, defaultdict
import numpy as np, pandas as pd
import pyarrow as pa, pyarrow.parquet as pq
from rfqbot.state import MarketState
from rfqbot.corr import CorrTable
from rfqbot.pricing import Params, fair_value
from rfqbot.risk import RiskBook, Limits
from rfqbot.bot import Bot, stable_frac

ROOT = pathlib.Path(__file__).resolve().parent.parent
NORM = ROOT / "data" / "norm"
OUT = ROOT / "out"


def hours(table):
    fs = sorted(glob.glob(str(NORM / table / "*.parquet")))
    full = {pathlib.Path(f).stem for f in fs if not f.endswith("_partial.parquet")}
    keep = [f for f in fs if not (f.endswith("_partial.parquet") and pathlib.Path(f).stem[:-8] in full)]
    return {pathlib.Path(f).stem.replace("_partial", ""): f for f in keep}


def settle_info(legs, S):
    """(time_ms, outcome) for a combo from leg resolutions, or None if not yet decided.
    outcome True = combo won, False = lost, None = void. A combo is lost at the first losing leg's resolution."""
    t_lose, t_all, void, unresolved = None, 0, False, False
    for _, m, side, _, _ in legs:
        s = S.get(m)
        if s is None or s[1] is None:
            unresolved = True
            continue
        y0, t = s
        if y0 == 0.5:
            void = True; t_all = max(t_all, t); continue
        won = (y0 == 1.0) == (side == 0)
        if not won:
            t_lose = t if t_lose is None else min(t_lose, t)
        t_all = max(t_all, t)
    if t_lose is not None:
        return t_lose, False
    if unresolved:
        return None
    return t_all, (None if void else True)


MARK_EVERY_MS = 300_000            # mark the open book every 5 minutes of replay time


def leg_prob_now(bot, leg, now, S):
    """Point-in-time probability of a leg for marking: resolved -> 0/1 (only after resolution), else market."""
    pos, m, side, p0, _ = leg
    s = S.get(m)
    if s is not None and s[1] is not None and s[1] <= now:
        y0 = s[0]
        return y0 if side == 0 else 1 - y0
    return bot.state.mark_prob(pos, now)        # last price seen at or before now


def mark_book(bot, now, S):
    fair_now = {}
    for k, pos in bot.risk.positions.items():
        legs = list({(l[1], l[2]): l for l in pos.legs}.values())     # a repeated leg counts once
        ps = [leg_prob_now(bot, l, now, S) for l in legs]
        if any(p is None for p in ps):
            continue
        # scale entry fair by the change in leg probabilities (keeps the entry dependence structure)
        r = 1.0
        for p, l in zip(ps, legs):
            r *= (p / l[3]) if l[3] > 0 else 1.0
        fair_now[k] = min(1.0, max(0.0, pos.fair * r))
    return bot.risk.mark(fair_now)


def run(sample=0.02, rho_scale=1.0, tag="base", params=None, limits=None, max_hours=None, verbose=True,
        start=None, end=None, corr_model="pooled"):
    t_start = time.time()
    table = CorrTable(json.loads((ROOT / "data" / "corr_table.json").read_text())
                      if (ROOT / "data" / "corr_table.json").exists() else {}, scale=rho_scale)
    state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
    st = pd.read_parquet(NORM / "settle" / "latest.parquet") if (NORM / "settle" / "latest.parquet").exists() else None
    S = {r.market: (r.y0, None if pd.isna(r.resolved_ms) else int(r.resolved_ms)) for r in st.itertuples()} if st is not None else {}
    if corr_model == "goals":                # challenger: soccer pairs get game-specific rho (rfqbot/goals.py)
        from rfqbot.goals import GoalsCorrTable
        table = GoalsCorrTable(table.t, rho_scale, state)
    bot = Bot(state, table, params or Params(), RiskBook(limits or Limits()))
    H_req, H_tr, H_md = hours("requests"), hours("trades"), hours("md")
    stems = sorted(set(H_req) & set(H_md))
    # replay window, hour stems YYYYMMDD-HH (UTC): start inclusive, end exclusive
    stems = [s for s in stems if (start is None or s >= start) and (end is None or s < end)]
    if max_hours:
        stems = stems[:max_hours]
    trades_all = pd.concat([pd.read_parquet(H_tr[s]) for s in stems if s in H_tr])
    traded_ids = set(trades_all.rfq_id)
    recs, fills, curve, expo, received = [], [], [], [], Counter()
    settle_heap = []
    seq = 0
    last_mark = [0]

    def do_settlements(now):
        while settle_heap and settle_heap[0][0] <= now:
            t, _, rid, outcome = heapq.heappop(settle_heap)
            if rid in bot.risk.positions:
                pnl = bot.risk.settle(rid, outcome)
                curve.append((t, bot.risk.cash_pnl, bot.risk.mtm, "settle"))

    for si, stem in enumerate(stems):
        # filter in Arrow before converting: an hour holds ~1.2M requests, we replay ~1-3% of them
        tbl = pq.read_table(H_req[stem])
        cnt = NORM / "counts" / f"{stem}.parquet"        # compact server recordings store a sample only
        received[stem] = int(pd.read_parquet(cnt).received.sum()) if cnt.exists() else tbl.num_rows
        ids = tbl.column("rfq_id").to_pylist()
        samp = [stable_frac(x) < sample for x in ids]
        keep = [s_ or (x in traded_ids) for x, s_ in zip(ids, samp)]
        R = tbl.filter(pa.array(keep)).to_pandas()
        R["sampled"] = [s_ for s_, k in zip(samp, keep) if k]
        T = pd.read_parquet(H_tr[stem]) if stem in H_tr else trades_all.iloc[:0]
        M = pd.read_parquet(H_md[stem])
        ev = []
        for t, g in M.groupby("t_ms"):
            ev.append((int(t), 0, "md", g))
        for r in R.itertuples(index=False):
            ev.append((int(r.recv_ms), 1, "req", r))
        for r in T.itertuples(index=False):
            ev.append((int(r.recv_ms), 2, "trade", r))
        ev.sort(key=lambda x: (x[0], x[1]))
        hour_end = None
        for t, _, kind, x in ev:
            do_settlements(t)
            if kind == "md":
                state.apply_snapshot(t, x.token.values, x.mid.values, x.spread.values)
                if t - last_mark[0] >= MARK_EVERY_MS:          # P&L curve point (drives max down/upswing)
                    mark_book(bot, t, S)
                    curve.append((t, bot.risk.cash_pnl, bot.risk.mtm, "mark"))
                    last_mark[0] = t
            elif kind == "req":
                rec = bot.on_request(x, t, weight=(1.0 / sample) if x.sampled else 0.0)
                rec.sampled = bool(x.sampled)
                recs.append(rec)
            else:
                pos = bot.on_trade(x, t)
                if pos is not None:
                    fills.append(pos)
                    s = settle_info(pos.legs, S)
                    if s is not None:
                        seq += 1
                        heapq.heappush(settle_heap, (s[0], seq, pos.rfq_id, s[1]))
            hour_end = t
        # finished RFQs are only needed for ~20 s (until their trade broadcast): keep memory bounded
        if hour_end is not None:
            cut = hour_end - 300_000
            bot.quotes = {k: v for k, v in bot.quotes.items() if v[0].t_ms >= cut}
        # hourly mark and exposure snapshot
        if hour_end is not None:
            mark_book(bot, hour_end, S)
            rb = bot.risk
            curve.append((hour_end, rb.cash_pnl, rb.mtm, "mark"))
            gm = max(rb.game_ml.values(), default=0.0)
            md_ = max((abs(v) for v in rb.market_delta.values()), default=0.0)
            expo.append({"t_ms": hour_end, "stem": stem, "equity": rb.equity(), "realized": rb.cash_pnl,
                         "mtm": rb.mtm, "collateral": rb.collateral, "open_positions": len(rb.positions),
                         "pending_gross": sum(v[1] for v in rb.pending.values()),
                         "pending_expected": rb.pending_expected(), "max_game_ml": gm, "max_market_delta": md_,
                         "games_exposed": sum(1 for v in rb.game_ml.values() if v > 1e-6),
                         "markets_exposed": sum(1 for v in rb.market_delta.values() if abs(v) > 1e-6),
                         "fills_so_far": len(fills), "drawdown": rb.drawdown()})
        if verbose:
            print(f"[{tag}] {stem}: {len(R):,} replayed, fills {len(fills)}, equity {bot.risk.equity():,.0f}, "
                  f"open {len(bot.risk.positions)} ({time.time() - t_start:.0f}s)", flush=True)
    # After the replay: apply settlements that are already known (games resolved after the last replayed hour).
    # This is evaluation, not decision-making: no quote is priced with it. Open positions are then marked at the
    # last leg prices seen in the replay.
    end_t = int(time.time() * 1000)
    do_settlements(end_t)
    mark_book(bot, end_t, S)
    curve.append((end_t, bot.risk.cash_pnl, bot.risk.mtm, "end"))
    Q = pd.DataFrame([{k: getattr(r, k) for k in r.__slots__} for r in recs])
    F = pd.DataFrame([{**{k: getattr(p, k) for k in ("rfq_id", "condition_id", "t_ms", "direction", "shares", "price",
                                                    "fair", "n_legs", "max_loss", "settled", "pnl")},
                       "games": "|".join(p.games), **p.tag} for p in fills])
    if len(F):
        open_ids = set(bot.risk.positions)
        F["open_at_end"] = F.rfq_id.isin(open_ids)
    C = pd.DataFrame(curve, columns=["t_ms", "realized", "mtm", "kind"])
    E = pd.DataFrame(expo)
    OUT.mkdir(exist_ok=True)
    Q.to_parquet(OUT / f"quotes_{tag}.parquet", index=False)
    F.to_parquet(OUT / f"fills_{tag}.parquet", index=False)
    C.to_parquet(OUT / f"curve_{tag}.parquet", index=False)
    E.to_parquet(OUT / f"exposure_{tag}.parquet", index=False)
    meta = {"tag": tag, "sample": sample, "rho_scale": rho_scale, "hours": stems, "received": dict(received),
            "n_traded_rfqs": len(traded_ids), "corr_model": corr_model,
            "goals_pairs_used": getattr(table, "used", None), "runtime_s": round(time.time() - t_start), "params": vars(bot.P),
            "limits": vars(bot.risk.L)}
    (OUT / f"meta_{tag}.json").write_text(json.dumps(meta, indent=1, default=str))
    # keep the open book for the correlated-exposure analysis
    p_last = {}                                  # last seen P(outcome 0) per market, for the loss simulation
    for pos in bot.risk.positions.values():
        for (pid, m, side, p0, g) in pos.legs:
            q = state.mark_prob(pid, end_t)
            if q is not None:
                p_last[m] = q if side == 0 else 1 - q
    pd.to_pickle({"positions": list(bot.risk.positions.values()), "S": S, "p_last": p_last}, OUT / f"book_{tag}.pkl")
    return Q, F, C, E, meta


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=float, default=0.02)
    ap.add_argument("--rho-scale", type=float, default=1.0)
    ap.add_argument("--tag", default=None)
    ap.add_argument("--max-hours", type=int, default=None)
    ap.add_argument("--no-risk", action="store_true", help="switch the inventory controls off (for comparison)")
    ap.add_argument("--inplay", action="store_true", help="also quote games already in play (for comparison)")
    ap.add_argument("--corr-model", default="pooled", choices=["pooled", "goals"],
                    help="pooled = frozen production model; goals = challenger (soccer goals model)")
    ap.add_argument("--start", default=None, help="first hour to replay, YYYYMMDD-HH UTC (inclusive)")
    ap.add_argument("--end", default=None, help="hour to stop at, YYYYMMDD-HH UTC (exclusive)")
    a = ap.parse_args()
    lim = None
    if a.no_risk:
        lim = Limits(collateral_frac=1e6, game_frac=1e6, market_delta_frac=1e6, combo_frac=1e6, pending_game_frac=1e6,
                     widen_k=0.0, skew_k=0.0, skew_floor=0.0, dd_widen=1e6, dd_stop=1e6)
    run(a.sample, a.rho_scale, a.tag or f"rho{a.rho_scale:g}", params=Params(quote_inplay=a.inplay), limits=lim,
        max_hours=a.max_hours, start=a.start, end=a.end,
        corr_model=a.corr_model)

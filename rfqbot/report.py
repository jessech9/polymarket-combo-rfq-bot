"""Backtest report: every metric the brief asks for, plus validation of the pricing against executed RFQs.

    python3 -m rfqbot.report --base rho1 --sens rho0,rho0.5,rho1,rho1.5   -> reports/REPORT_RESULTS.md + charts

Counting. Traded RFQs are all replayed; other RFQs are replayed at sample rate s. Population counts are estimated with
weights 1 (traded) and 1/s (not traded), i.e. each RFQ counted once in expectation. Received totals are exact.
"""
import argparse, json, math, pathlib
from collections import defaultdict
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.special import ndtri
from rfqbot.corr import CorrTable, classify, nearest_corr
from rfqbot.state import MarketState

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
REP = ROOT / "reports"
NORM = ROOT / "data" / "norm"
INK, MUTED, GRID = "#1f2328", "#59636e", "#d0d7de"
C1, C2, C3, C4 = "#2f6fdb", "#e07b39", "#2e9e6b", "#9b59b6"     # fixed series order


def style(ax, title, ylabel=None):
    ax.set_title(title, loc="left", fontsize=11, color=INK)
    if ylabel:
        ax.set_ylabel(ylabel, color=MUTED, fontsize=9)
    ax.grid(axis="y", color=GRID, lw=0.6)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8)


def load(tag):
    Q = pd.read_parquet(OUT / f"quotes_{tag}.parquet")
    F = pd.read_parquet(OUT / f"fills_{tag}.parquet")
    C = pd.read_parquet(OUT / f"curve_{tag}.parquet")
    E = pd.read_parquet(OUT / f"exposure_{tag}.parquet")
    meta = json.loads((OUT / f"meta_{tag}.json").read_text())
    Q["traded"] = Q.traded_price.notna()
    Q["w"] = np.where(Q.traded, 1.0, 1.0 / meta["sample"])
    return Q, F, C, E, meta


def swings(eq):
    """Max downswing (largest peak-to-trough drop) and max upswing (largest trough-to-peak rise)."""
    eq = np.asarray(eq, float)
    if len(eq) == 0:
        return 0.0, 0.0
    peak, trough, dd, ru = eq[0], eq[0], 0.0, 0.0
    for x in eq:
        peak = max(peak, x); trough = min(trough, x)
        dd = max(dd, peak - x); ru = max(ru, x - trough)
    return dd, ru


COHORT_LAG_H = 6        # a game is "finished" 6 h after its scheduled start


def game_starts():
    mk = pd.read_parquet(NORM / "markets" / "latest.parquet", columns=["game", "start"])
    t = pd.to_datetime(mk.start, utc=True, errors="coerce", format="mixed")
    return (t.groupby(mk.game).max().dropna().astype("int64") // 1_000_000).to_dict()


def settle_check_ms():
    p = NORM / "settle" / "latest.parquet"
    return int(p.stat().st_mtime * 1000) if p.exists() else 0


def add_cohort(F):
    """F['cohort'] = every game of the combo was scheduled to finish (start + 6 h) before the last settlement check.
    Chosen by schedule, not by outcome: a combo can be settled as lost when its first leg loses, while a win needs every
    leg, so 'fills settled so far' over-represents the bot's wins (it is usually the seller)."""
    if not len(F):
        F["cohort"] = []
        return F
    gs, T = game_starts(), settle_check_ms()
    lag = COHORT_LAG_H * 3_600_000
    F["cohort"] = [all(g in gs and gs[g] + lag <= T for g in str(x).split("|")) for x in F.games]
    return F


def summary(Q, F, C, meta):
    rec = sum(meta["received"].values())
    w = Q.w
    st = Q.status
    quoted = w[st != "REJECTED"].sum()
    out = {
        "received": rec,
        "rejected": w[st == "REJECTED"].sum(),
        "quoted": quoted,
        "expired": w[st == "QUOTED"].sum(),          # quoted, RFQ never traded
        "lost": w[st == "LOST"].sum(),
        "declined": w[st == "DECLINED"].sum(),
        "executed": w[st == "EXECUTED"].sum(),
    }
    tq = Q[Q.traded]
    out["traded_rfqs"] = len(tq)
    out["traded_quoted"] = int((tq.status != "REJECTED").sum())
    out["quote_rate"] = quoted / max(1, w.sum())
    out["exec_rate_of_quotes"] = out["executed"] / max(1, quoted)
    out["win_rate_traded"] = out["executed"] / max(1, out["traded_quoted"])
    out["expected_pnl"] = float(F.edge_usd.sum()) if len(F) else 0.0
    F = add_cohort(F) if "cohort" not in F else F
    c = F[F.cohort] if len(F) else F
    out["cohort"] = len(c)
    out["settled"] = int(c.settled.sum()) if len(c) else 0          # cohort fills already resolved
    out["realized_pnl"] = float(c.loc[c.settled, "pnl"].sum()) if len(c) else 0.0
    out["expected_pnl_settled"] = float(c.edge_usd.sum()) if len(c) else 0.0      # expected P&L of the whole cohort
    out["realized_pnl_all_settled"] = float(F.loc[F.settled, "pnl"].sum()) if len(F) else 0.0
    out["open_mtm"] = float(C.mtm.iloc[-1]) if len(C) else 0.0
    eq = (C.realized + C.mtm).values
    out["max_downswing"], out["max_upswing"] = swings(eq)
    out["notional"] = float((F.shares * F.price).sum()) if len(F) else 0.0
    return out


def by_group(Q, F, key):
    g = Q[Q.status != "REJECTED"].groupby(key).w.sum().rename("quoted")
    r = Q.groupby(key).w.sum().rename("replayed (weighted)")
    if len(F):
        F = add_cohort(F) if "cohort" not in F else F
        ok = F.cohort & F.settled
        f = F.groupby(key).agg(fills=("rfq_id", "size"), notional=("price", lambda s: float((F.loc[s.index, "shares"] * s).sum())),
                               expected_pnl=("edge_usd", "sum"),
                               settled=("settled", lambda s: int(ok[s.index].sum())),
                               realized_pnl=("pnl", lambda s: float(s[ok[s.index]].sum())),
                               exp_pnl_settled=("edge_usd", lambda s: float(s[F.loc[s.index, "cohort"]].sum())))
    else:
        f = pd.DataFrame()
    t = pd.concat([r, g, f], axis=1).fillna(0)
    t["quote_rate"] = t["quoted"] / t["replayed (weighted)"].clip(lower=1)
    return t


def fmt_table(df, cols, fmts):
    head = "| " + " | ".join([df.index.name or ""] + cols) + " |\n|" + "---|" * (len(cols) + 1) + "\n"
    rows = []
    for i, r in df.iterrows():
        rows.append("| " + " | ".join([str(i)] + [fmts.get(c, "{:,.0f}").format(r[c]) for c in cols]) + " |")
    return head + "\n".join(rows)


def correlated_exposure(tag, table_scale=1.0, nsim=4000, seed=1):
    """Monte Carlo loss distribution of the open book at the end, using the pricing copula (games independent,
    legs inside a game correlated) vs. treating every leg as independent.
    - Each market's probability is its last price seen in the replay (entry price if none).
    - Mutually exclusive markets (same neg-risk group: '1-0' / '2-1' exact scores, 'A wins' / 'B wins' / 'draw') are
      drawn as ONE categorical outcome, so two of them can never both happen.
    - Remaining markets of a game share the copula; markets already resolved are fixed at their result."""
    b = pd.read_pickle(OUT / f"book_{tag}.pkl")
    P, S, p_last = b["positions"], b["S"], b.get("p_last", {})
    if not P:
        return None
    state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
    tab = json.loads((ROOT / "data" / "corr_table.json").read_text()) if (ROOT / "data" / "corr_table.json").exists() else {}
    mkts = {}
    for pos in P:
        for (pid, m, side, p, g) in pos.legs:
            if m not in mkts:
                p0 = p_last.get(m, p if side == 0 else 1 - p)              # P(outcome 0)
                mkts[m] = (pid, g, min(max(p0, 1e-6), 1 - 1e-6))
    res = {}
    for name, scale in (("model", table_scale), ("independent", 0.0)):
        T = CorrTable(tab, scale)
        rng = np.random.default_rng(seed)
        out0, by_game, groups = {}, defaultdict(list), defaultdict(list)
        for m, (pid, g, p0) in mkts.items():
            s = S.get(m)
            if s is not None and s[1] is not None:
                out0[m] = np.full(nsim, s[0] >= 0.5)
                continue
            x = state.pos.get(pid)
            if x is None:
                out0[m] = rng.random(nsim) < p0
                continue
            if x[0].negrisk:
                groups[x[0].negrisk].append((m, p0))
            else:
                by_game[g].append((m, x[0], p0))
        for grp, ms in groups.items():                       # one winner (or none of these) per exclusive group
            pr = np.array([q for _, q in ms])
            if pr.sum() > 1:
                pr = pr / pr.sum()
            k = rng.choice(len(ms) + 1, size=nsim, p=np.append(pr, max(0.0, 1 - pr.sum())))
            for i, (m, _) in enumerate(ms):
                out0[m] = k == i
        for g, ms in by_game.items():
            n = len(ms)
            R = np.eye(n)
            for i in range(n):
                for j in range(i + 1, n):
                    cls, sg = classify((ms[i][1], 0), (ms[j][1], 0), ms[i][2], ms[j][2])
                    r, _ = T.rho(cls, sg)
                    R[i, j] = R[j, i] = r
            R = nearest_corr(R)
            Z = rng.multivariate_normal(np.zeros(n), R, size=nsim, method="eigh")
            for k, (m, mk, p0) in enumerate(ms):
                out0[m] = Z[:, k] <= ndtri(p0)
        pnl = np.zeros(nsim)
        for pos in P:
            win = np.ones(nsim, bool)
            for (pid, m, side, p, g) in pos.legs:
                o = out0[m]
                win &= (o if side == 0 else ~o)
            pnl += pos.shares * ((pos.price - win) if pos.direction == "short" else (win - pos.price))
        loss = -pnl
        q99 = np.quantile(loss, 0.99)
        res[name] = {"mean_pnl": float(pnl.mean()), "VaR95": float(np.quantile(loss, 0.95)), "VaR99": float(q99),
                     "CVaR99": float(loss[loss >= q99].mean()), "worst": float(loss.max())}
    return res


def pricing_validation(Q):
    """Our fair value vs the prices other makers actually filled at (traded RFQs, BUY side)."""
    t = Q[Q.traded & Q.fair.notna() & (Q.direction == "BUY") & (Q.fair > 0)].copy()
    t["ratio"] = t.traded_price / t.fair
    t["ratio_indep"] = t.traded_price / t.indep
    return t


_OUTCOMES = None


def traded_outcomes():
    """rfq_id -> combo result (True/False) for traded RFQs in the finished-game cohort (every game scheduled to have
    ended COHORT_LAG_H before the last settlement check), chosen by schedule so early losses are not over-represented."""
    global _OUTCOMES
    if _OUTCOMES is not None:
        return _OUTCOMES
    import glob
    from rfqbot.backtest import settle_info
    T = pd.concat([pd.read_parquet(f, columns=["rfq_id", "legs"]) for f in glob.glob(str(NORM / "trades" / "*.parquet"))
                   if not f.endswith("_partial.parquet")])
    mk = pd.read_parquet(NORM / "markets" / "latest.parquet", columns=["pos", "market", "side", "game"])
    pm = {r.pos: (r.market, r.side, r.game) for r in mk.itertuples()}
    gs, Tchk, lag = game_starts(), settle_check_ms(), COHORT_LAG_H * 3_600_000
    st = pd.read_parquet(NORM / "settle" / "latest.parquet")
    S = {r.market: (r.y0, 0) for r in st.itertuples()}
    out = {}
    for r in T.itertuples():
        legs = []
        for p in r.legs:
            if p not in pm:
                legs = None; break
            m, side, g = pm[p]
            if g not in gs or gs[g] + lag > Tchk:
                legs = None; break
            legs.append((p, m, side, 0.5, ""))
        if legs:
            s = settle_info(legs, S)
            if s is not None and s[1] is not None:
                out[r.rfq_id] = bool(s[1])
    _OUTCOMES = out
    return out


def calibration(Q):
    """Log loss and Brier of our fair vs the independence fair, on traded RFQs whose combo has settled."""
    o = traded_outcomes()
    t = Q[Q.traded & Q.fair.notna() & (Q.fair > 0) & Q.rfq_id.isin(o.keys())].copy()
    if not len(t):
        return None
    t["y"] = t.rfq_id.map(o).astype(float)
    res = {}
    for name, d in (("all", t), ("same-game", t[t.same_game]), ("multi-game", t[~t.same_game])):
        if not len(d):
            continue
        r = {"n": len(d), "win rate": d.y.mean()}
        for col in ("fair", "indep"):
            p = d[col].clip(1e-4, 1 - 1e-4)
            r[f"logloss {col}"] = float(-np.mean(d.y * np.log(p) + (1 - d.y) * np.log(1 - p)))
            r[f"brier {col}"] = float(np.mean((p - d.y) ** 2))
            r[f"mean {col}"] = float(p.mean())
        res[name] = r
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="rho1")
    ap.add_argument("--sens", default="rho0,rho0.5,rho1,rho1.5")
    ap.add_argument("--norisk", default="norisk", help="tag of the replay with inventory controls off")
    ap.add_argument("--inplay", default="inplay", help="tag of the replay that also quotes games in play")
    a = ap.parse_args()
    REP.mkdir(exist_ok=True)
    Q, F, C, E, meta = load(a.base)
    s = summary(Q, F, C, meta)
    L = []
    hrs = meta["hours"]
    L.append(f"# Backtest results\n\nData: {len(hrs)} hours of the live Polymarket combo RFQ feed, "
             f"{hrs[0]} to {hrs[-1]} UTC. Replay sample for non-traded RFQs: {100 * meta['sample']:g}%. "
             f"Capital $50,000. Correlation scale {meta['rho_scale']:g} (1 = fitted).\n")
    L.append("## RFQ funnel\n")
    L.append("| | count | note |\n|---|---|---|")
    L.append(f"| RFQs received | {s['received']:,.0f} | exact; includes the ~1/s re-sends from open slips |")
    L.append(f"| quoted | {s['quoted']:,.0f} | estimated from the replay sample |")
    L.append(f"| rejected | {s['rejected']:,.0f} | reasons below |")
    L.append(f"| expired | {s['expired']:,.0f} | quoted, requester never accepted any quote |")
    L.append(f"| lost to a better quote | {s['lost']:,.0f} | RFQ traded at a better price than ours |")
    L.append(f"| declined at last look | {s['declined']:,.0f} | we were best, fair moved through our price |")
    L.append(f"| executed | {s['executed']:,.0f} | |")
    L.append(f"\nQuote rate {100 * s['quote_rate']:.1f}% of RFQs. Execution rate {100 * s['exec_rate_of_quotes']:.3f}% of "
             f"quotes. Of the {s['traded_rfqs']:,} RFQs that traded, we quoted {s['traded_quoted']:,} and won "
             f"{s['executed']:,.0f} ({100 * s['win_rate_traded']:.1f}% of those we quoted).\n")
    rr = Q[Q.status == "REJECTED"].groupby("reason").w.sum().sort_values(ascending=False)
    L.append("Reject reasons (weighted):\n\n| reason | RFQs | share |\n|---|---|---|")
    for k, v in rr.head(12).items():
        L.append(f"| {k} | {v:,.0f} | {100 * v / rr.sum():.1f}% |")
    L.append("\n## P&L\n")
    L.append("| | $ |\n|---|---|")
    L.append(f"| expected P&L at fill (edge vs our fair) | {s['expected_pnl']:,.2f} |")
    L.append(f"| finished-game cohort: fills whose games were all scheduled to end {COHORT_LAG_H} h before the last "
             f"settlement check | {s['cohort']:,} of {len(F):,} fills |")
    L.append(f"| realized P&L of the cohort ({s['settled']:,} of {s['cohort']:,} resolved) | {s['realized_pnl']:,.2f} |")
    L.append(f"| expected P&L of the cohort (edge at fill) | {s['expected_pnl_settled']:,.2f} |")
    L.append(f"| open positions, mark to market | {s['open_mtm']:,.2f} |")
    L.append(f"| max downswing (peak to trough, realized + MTM) | {s['max_downswing']:,.2f} |")
    L.append(f"| max upswing (trough to peak) | {s['max_upswing']:,.2f} |")
    L.append(f"| notional filled | {s['notional']:,.2f} |")
    # charts: equity, exposure
    fig, ax = plt.subplots(figsize=(8, 3.2))
    t = pd.to_datetime(C.t_ms, unit="ms")
    ax.plot(t, C.realized + C.mtm, color=C1, lw=1.6, label="realized + mark to market")
    ax.plot(t, C.realized, color=C2, lw=1.2, label="realized")
    style(ax, "P&L over the replay ($)")
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout(); fig.savefig(REP / "pnl.png", dpi=150); plt.close(fig)
    L.append("\n![P&L](pnl.png)\n")
    if len(E):
        fig, axs = plt.subplots(1, 3, figsize=(11, 3))
        te = pd.to_datetime(E.t_ms, unit="ms")
        axs[0].plot(te, E.collateral, color=C1, lw=1.6); style(axs[0], "Collateral at risk ($)")
        axs[1].plot(te, E.max_game_ml, color=C2, lw=1.6); style(axs[1], "Largest single-game exposure ($)")
        axs[2].plot(te, E.max_market_delta, color=C3, lw=1.6); style(axs[2], "Largest market delta ($ per 1.00)")
        for x in axs:
            x.tick_params(axis="x", rotation=30)
        fig.tight_layout(); fig.savefig(REP / "exposure.png", dpi=150); plt.close(fig)
        L.append("## Inventory and correlated exposure over time\n\n![exposure](exposure.png)\n")
        L.append("| | max | at end |\n|---|---|---|")
        for c, nm in (("collateral", "collateral at risk ($)"), ("open_positions", "open positions"),
                      ("max_game_ml", "largest game exposure ($)"), ("max_market_delta", "largest market delta ($/1.00)"),
                      ("games_exposed", "games with exposure"), ("pending_gross", "pending quotes, gross max loss ($, replayed quotes)"),
                      ("pending_expected", "pending, expected ($)")):
            L.append(f"| {nm} | {E[c].max():,.0f} | {E[c].iloc[-1]:,.0f} |")
    ce = correlated_exposure(a.base, meta["rho_scale"])
    if ce:
        L.append("\nLoss distribution of the open book at the end (Monte Carlo, 4,000 draws). 'model' uses the same "
                 "same-game correlations as pricing; 'independent' treats every leg as independent. The gap is the "
                 "correlated exposure.\n")
        L.append("| | mean P&L | VaR 95% | VaR 99% | CVaR 99% | worst draw |\n|---|---|---|---|---|---|")
        for k, v in ce.items():
            L.append(f"| {k} | {v['mean_pnl']:,.0f} | {v['VaR95']:,.0f} | {v['VaR99']:,.0f} | {v['CVaR99']:,.0f} | {v['worst']:,.0f} |")
    # by market type and size
    for key, title in (("sport", "market type (sport of the legs; 'mixed' = several sports)"),
                       ("same_game", "same-game legs (True = at least two legs from one game)"),
                       ("size_bucket", "combo size (legs)")):
        F2 = F.copy()
        Q2 = Q.copy()
        if key == "sport":      # rejected before any leg was priced: sport unknown
            Q2["sport"] = Q2.sport.replace("", "(legs not priced)")
        tb = by_group(Q2, F2, key)
        tb.index.name = key
        L.append(f"\n## Results by {title}\n")
        cols = [c for c in ["replayed (weighted)", "quoted", "quote_rate", "fills", "notional", "expected_pnl", "settled",
                            "realized_pnl", "exp_pnl_settled"] if c in tb.columns]
        L.append(fmt_table(tb.sort_values("quoted", ascending=False), cols,
                           {"quote_rate": "{:.1%}", "expected_pnl": "{:,.2f}", "realized_pnl": "{:,.2f}",
                            "exp_pnl_settled": "{:,.2f}", "notional": "{:,.0f}"}))
    # pricing validation
    v = pricing_validation(Q)
    if len(v):
        L.append("\n## Pricing check against executed RFQs\n")
        L.append("For RFQs that traded (requester BUY), the winning maker's price divided by our fair value. Above 1 "
                 "means the market charged more than our fair.\n")
        L.append("| legs | RFQs | median price / our fair | median price / independent fair |\n|---|---|---|---|")
        for b, d in v.groupby("size_bucket"):
            L.append(f"| {b} | {len(d)} | {d.ratio.median():.3f} | {d.ratio_indep.median():.3f} |")
        fig, ax = plt.subplots(figsize=(5, 4.2))
        for flag, col, lab in ((False, C1, "legs from different games"), (True, C2, "same-game legs")):
            d = v[v.same_game == flag]
            ax.scatter(d.fair, d.traded_price, s=9, color=col, alpha=0.55, lw=0, label=f"{lab} ({len(d)})")
        lo = max(1e-3, min(v.fair.min(), v.traded_price.min()))
        ax.plot([lo, 1], [lo, 1], color=MUTED, lw=0.8, ls="--", label="price = our fair")
        ax.set_xscale("log"); ax.set_yscale("log")
        ax.set_xlabel("our fair value at the RFQ", color=MUTED, fontsize=9)
        style(ax, "Executed price vs our fair (traded RFQs, BUY)", "executed price")
        ax.legend(frameon=False, fontsize=7, loc="upper left")
        fig.tight_layout(); fig.savefig(REP / "pricing_check.png", dpi=150); plt.close(fig)
        L.append("\n![pricing check](pricing_check.png)\n")
        sg = v[v.same_game]
        if len(sg):
            L.append(f"\nSame-game combos ({len(sg)}): median price / our fair {sg.ratio.median():.3f}, "
                     f"price / independent fair {sg.ratio_indep.median():.3f}. Mean absolute log error: "
                     f"ours {np.mean(np.abs(np.log(sg.ratio))):.3f}, independent {np.mean(np.abs(np.log(sg.ratio_indep))):.3f}.")
    cal = calibration(Q)
    if cal:
        L.append("\n## Calibration on settled combos\n")
        L.append("Every traded RFQ whose combo has settled (ours or another maker's), scored against the outcome. "
                 "'fair' is our dependence-aware fair value at the RFQ time, 'indep' multiplies the leg prices. Lower "
                 "log loss / Brier is better.\n")
        L.append("| combos | n | combo win rate | mean fair | mean indep | log loss fair | log loss indep | Brier fair | Brier indep |\n|---|---|---|---|---|---|---|---|---|")
        for k, r in cal.items():
            L.append(f"| {k} | {r['n']:,} | {r['win rate']:.3f} | {r['mean fair']:.3f} | {r['mean indep']:.3f} | "
                     f"{r['logloss fair']:.4f} | {r['logloss indep']:.4f} | {r['brier fair']:.4f} | {r['brier indep']:.4f} |")
    # sensitivity
    rows = []
    for tg in a.sens.split(","):
        if not (OUT / f"meta_{tg}.json").exists():
            continue
        q, f, c, e, m = load(tg)
        x = summary(q, f, c, m)
        vv = pricing_validation(q)
        sgv = vv[vv.same_game]
        c2 = calibration(q) or {}
        sgc = c2.get("same-game", {})
        rows.append((m["rho_scale"], x["quote_rate"], x["executed"], x["notional"], x["expected_pnl"], x["realized_pnl"],
                     x["settled"], x["max_downswing"],
                     float(np.mean(np.abs(np.log(sgv.ratio)))) if len(sgv) else float("nan"), len(sgv),
                     sgc.get("logloss fair", float("nan")), sgc.get("n", 0)))
    if rows:
        L.append("\n## Sensitivity to correlation\n")
        L.append("Same replay with every fitted same-game correlation multiplied by a scale (0 = independence, "
                 "1 = fitted). Pricing gap = mean |log(executed price / our fair)| on same-game RFQs that traded "
                 "(how far we are from where the market cleared). Same-game log loss = calibration of our fair on "
                 "settled same-game combos.\n")
        L.append("| rho scale | quote rate | fills | notional $ | expected P&L $ | realized P&L $ | settled | max downswing $ | same-game pricing gap (n) | same-game log loss (n) |\n|---|---|---|---|---|---|---|---|---|---|")
        for r in sorted(rows):
            L.append(f"| {r[0]:g} | {100 * r[1]:.1f}% | {r[2]:,.0f} | {r[3]:,.0f} | {r[4]:,.2f} | {r[5]:,.2f} | {r[6]:,} | "
                     f"{r[7]:,.2f} | {r[8]:.3f} ({r[9]}) | {r[10]:.4f} ({r[11]}) |")
    # design choices switched off one at a time
    runs = [("base", a.base)] + [(nm, tg) for nm, tg in (("inventory controls off", a.norisk),
                                                          ("also quote games in play", a.inplay))
                                 if (OUT / f"meta_{tg}.json").exists()]
    if len(runs) > 1:
        L.append("\n## What the design choices do\n")
        L.append("Same replay (fitted correlations) with one choice switched off. 'inventory controls off': every "
                 "limit, widening, skew and the drawdown stop removed. 'also quote games in play': quote legs whose "
                 "game has started, using the same once-a-minute leg prices.\n")
        L.append("| | " + " | ".join(nm for nm, _ in runs) + " |\n|---|" + "---|" * len(runs))
        res = {}
        for nm, tg in runs:
            q, f, c, e, m = load(tg)
            x = summary(q, f, c, m)
            ce2 = correlated_exposure(tg, m["rho_scale"])
            res[nm] = (x, e, ce2)
        rows2 = [("fills", lambda x, e, c: f"{x['executed']:,.0f}"),
                 ("notional filled $", lambda x, e, c: f"{x['notional']:,.0f}"),
                 ("expected P&L $", lambda x, e, c: f"{x['expected_pnl']:,.2f}"),
                 ("realized P&L $ (settled)", lambda x, e, c: f"{x['realized_pnl']:,.2f}"),
                 ("open MTM $", lambda x, e, c: f"{x['open_mtm']:,.2f}"),
                 ("max downswing $", lambda x, e, c: f"{x['max_downswing']:,.2f}"),
                 ("max collateral at risk $", lambda x, e, c: f"{e.collateral.max():,.0f}" if len(e) else "-"),
                 ("max single-game exposure $", lambda x, e, c: f"{e.max_game_ml.max():,.0f}" if len(e) else "-"),
                 ("max market delta $/1.00", lambda x, e, c: f"{e.max_market_delta.max():,.0f}" if len(e) else "-"),
                 ("end book VaR 99% (model) $", lambda x, e, c: f"{c['model']['VaR99']:,.0f}" if c else "-"),
                 ("end book CVaR 99% (model) $", lambda x, e, c: f"{c['model']['CVaR99']:,.0f}" if c else "-")]
        for nm, fn in rows2:
            L.append(f"| {nm} | " + " | ".join(fn(*res[r]) for r, _ in runs) + " |")
    (REP / "REPORT_RESULTS.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()

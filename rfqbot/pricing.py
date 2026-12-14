"""Combo pricing: leg fair values -> dependence-aware combo fair value -> quote with itemized adjustments.

Leg fair value
- The leg's market midpoint from the latest snapshot strictly before the RFQ time (rfqbot/marketdata.py records one
  per minute). A leg on side 1 (NO, Under, second team) is priced at 1 - mid.
- Rejected if the snapshot is older than MAX_AGE_S, if there is no two-sided book, or if the spread is wider than
  MAX_SPREAD (the midpoint is not a usable estimate then).

Combo fair value
- Legs are grouped by game. Games are independent, so the combo fair is the product of per-game block values.
- Inside a game, exact relations are applied first (duplicates, contradictions, mutually exclusive neg-risk outcomes,
  soccer exact score vs legs decided by the score), then the remaining legs are priced with the Gaussian copula and
  the pairwise correlations from rfqbot/corr.py.

Quote (see quote()): fair +/- the sum of itemized adjustments, each with a one-line reason.
"""
import math
from dataclasses import dataclass, field
import numpy as np
from rfqbot.corr import classify, joint_prob, CorrTable
from rfqbot.legs import settles_from_score

MAX_AGE_S = 180
MAX_SPREAD = 0.10
MIN_FAIR, MAX_FAIR = 0.002, 0.995
MAX_LEGS = 15


@dataclass
class Leg:
    pos: str
    mk: object            # legs.Market
    side: int
    p: float              # leg probability (side-adjusted)
    spread: float
    age_s: float


@dataclass
class Fair:
    fair: float
    indep: float
    lo: float             # fair at the low end of the correlation uncertainty band
    hi: float
    n_games: int
    max_block: int
    notes: list = field(default_factory=list)
    pairs: list = field(default_factory=list)   # (class, rho) used, for reporting
    reject: str | None = None


def price_block(legs, table: CorrTable, notes, pairs):
    """Fair value of the legs of one game: (value, low, high) or (0,0,0) if impossible."""
    # 1. duplicates and contradictions
    uniq = {}
    for L in legs:
        k = L.mk.id
        if k in uniq:
            if uniq[k].side != L.side:
                notes.append(f"contradiction: both sides of '{L.mk.question[:50]}'")
                return 0.0, 0.0, 0.0
            continue
        uniq[k] = L
    legs = list(uniq.values())
    # 2. mutually exclusive outcomes (same neg-risk group)
    groups = {}
    for L in legs:
        if L.mk.negrisk:
            groups.setdefault(L.mk.negrisk, []).append(L)
    for g, G in groups.items():
        if len(G) < 2:
            continue
        Y = [L for L in G if L.side == 0]
        N = [L for L in G if L.side == 1]
        if len(Y) >= 2:
            notes.append(f"mutually exclusive YES legs in one group ({len(Y)}): combo cannot win")
            return 0.0, 0.0, 0.0
        if len(Y) == 1:
            legs = [L for L in legs if L not in N]          # 'A wins' already implies 'B does not win'
            notes.append(f"exclusive group: {len(N)} NO leg(s) implied by the YES leg, dropped")
        else:
            p_none = max(0.0, 1.0 - sum(1 - L.p for L in N))  # none of these outcomes happens
            keep = N[0]
            legs = [L for L in legs if L not in N]
            legs.append(Leg(pos=keep.pos, mk=keep.mk, side=keep.side, p=p_none, spread=keep.spread, age_s=keep.age_s))
            notes.append(f"exclusive group: {len(N)} NO legs combined exactly (P = 1 - sum of YES prices)")
    # 3. soccer exact score decides other legs
    es = [L for L in legs if L.mk.family == "soccer_exact_score" and L.side == 0 and L.mk.score]
    if es:
        g1, g2 = es[0].mk.score
        kept = []
        for L in legs:
            if L is es[0]:
                kept.append(L); continue
            v = settles_from_score(L.mk, L.side, g1, g2)
            if v is False:
                notes.append(f"exact score {g1}-{g2} rules out '{L.mk.question[:40]}': combo cannot win")
                return 0.0, 0.0, 0.0
            if v is None:
                kept.append(L)
        if len(kept) < len(legs):
            notes.append(f"exact score {g1}-{g2} implies {len(legs) - len(kept)} leg(s), dropped")
        legs = kept
    # 4. copula on what is left
    n = len(legs)
    p = np.array([L.p for L in legs])
    if n == 1:
        return float(p[0]), float(p[0]), float(p[0])
    R = np.eye(n); Rlo = np.eye(n); Rhi = np.eye(n)
    for i in range(n):
        for j in range(i + 1, n):
            cls, s = classify((legs[i].mk, legs[i].side), (legs[j].mk, legs[j].side), legs[i].p, legs[j].p)
            # the frozen CorrTable has no pair_rho: one rho per class. Challenger tables (rfqbot/goals.py) can make
            # it depend on the two legs and the game.
            r, band = table.pair_rho(legs[i], legs[j], cls, s) if hasattr(table, "pair_rho") else table.rho(cls, s)
            pairs.append((cls, round(r, 3)))
            R[i, j] = R[j, i] = r
            # band direction: move every pair towards more positive dependence (hi) / less (lo)
            Rhi[i, j] = Rhi[j, i] = min(0.98, r + band)
            Rlo[i, j] = Rlo[j, i] = max(-0.98, r - band)
    v = joint_prob(p, R)
    a, b = joint_prob(p, Rlo), joint_prob(p, Rhi)
    return v, min(a, b, v), max(a, b, v)


def fair_value(legs, table: CorrTable):
    notes, pairs = [], []
    if not legs:
        return Fair(0, 0, 0, 0, 0, 0, reject="no legs")
    games = {}
    for L in legs:
        games.setdefault(L.mk.game, []).append(L)
    f = lo = hi = 1.0
    for g, G in games.items():
        v, a, b = price_block(G, table, notes, pairs)
        f, lo, hi = f * v, lo * a, hi * b
    indep = float(np.prod([L.p for L in legs]))
    res = Fair(fair=f, indep=indep, lo=lo, hi=hi, n_games=len(games), max_block=max(len(G) for G in games.values()),
               notes=notes, pairs=pairs)
    if f <= 0:
        res.reject = "combo cannot win (exclusive or contradictory legs)"
    return res


@dataclass
class Params:
    base_edge: float = 0.03        # target edge as a fraction of fair value
    min_edge: float = 0.002        # absolute floor (price units)
    hedge_frac: float = 0.5        # fraction of the legs' half-spreads charged (cost of hedging legs on the CLOB)
    model_frac: float = 0.5        # fraction of the correlation-uncertainty range charged
    legs_edge: float = 0.005       # extra edge per leg beyond 2, fraction of fair (pick-off risk grows with legs)
    size_edge: float = 0.01        # extra edge per $1,000 of max loss, fraction of fair
    stale_edge: float = 0.002      # extra edge per minute of leg snapshot age, fraction of fair
    quote_inplay: bool = False     # quote legs whose game has started? (needs sub-second prices we don't have)


def quote(fair: Fair, legs, direction, max_loss_usd, p: Params, risk_widen=1.0, risk_skew=0.0):
    """Price a quote. direction is the requester's: BUY (we sell YES at ask) or SELL (we buy YES at bid).
    risk_widen multiplies the total edge; risk_skew (fraction of fair, + = more expensive for the requester when
    they BUY and less generous when they SELL) comes from the inventory manager. Returns (price, items)."""
    F = fair.fair
    items = []
    base = max(p.min_edge, p.base_edge * F)
    items.append(("base edge", base, f"{100 * p.base_edge:.1f}% of fair (min {p.min_edge:.3f})"))
    hedge = p.hedge_frac * sum((L.spread / 2) * F / max(L.p, 1e-6) for L in legs)
    items.append(("leg spreads", hedge, f"{100 * p.hedge_frac:.0f}% of each leg's half-spread, scaled by the combo's "
                                        f"sensitivity F/p_i"))
    model = p.model_frac * (fair.hi - fair.lo)
    if model > 0:
        items.append(("correlation uncertainty", model, f"{100 * p.model_frac:.0f}% of the fair range "
                                                        f"[{fair.lo:.4f}, {fair.hi:.4f}] from the rho bands"))
    extra_legs = max(0, len(legs) - 2)
    if extra_legs:
        items.append(("leg count", p.legs_edge * extra_legs * F, f"{extra_legs} legs beyond 2"))
    if max_loss_usd > 0:
        items.append(("size", p.size_edge * (max_loss_usd / 1000) * F, f"max loss ${max_loss_usd:,.0f}"))
    age_min = max((L.age_s for L in legs), default=0) / 60
    if age_min > 1:
        items.append(("stale data", p.stale_edge * age_min * F, f"oldest leg price {age_min:.1f} min old"))
    edge = sum(x[1] for x in items)
    if risk_widen != 1.0:
        items.append(("inventory widen", edge * (risk_widen - 1), f"x{risk_widen:.2f} from limit utilization"))
        edge *= risk_widen
    if risk_skew:
        items.append(("inventory skew", risk_skew * F, "existing exposure to these legs"))
    total = edge + risk_skew * F
    if direction == "BUY":
        price = F + total
    else:
        price = F - total
    price = round(min(0.999, max(0.001, price)), 4)
    return price, items

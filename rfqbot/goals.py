"""Challenger dependence model for soccer: game-specific correlations from a goals model.

Why: the frozen model uses one correlation per pair type (e.g. "win x total"), averaged over all games. In soccer the
real dependence depends on the matchup: "Arsenal win" and "Over 2.5" go together much more when Arsenal is expected to
score most of the goals. A goals model captures that from the game's own prices.

How:
1. Each team's goals are Poisson with means l1, l2 (independent). Every full-time soccer market is an event on the final
   score (g1, g2): win, draw, over/under, handicap, team total, both teams to score.
2. For a game, l1 and l2 are chosen so the model's probabilities match that game's current market prices as closely as
   possible (least squares on the probabilities, plus a weak prior that keeps them sensible when few prices exist).
3. For a pair of legs, the goals model gives P(A), P(B) and P(A and B). We convert that into the Gaussian-copula
   correlation rho that reproduces the same joint probability given P(A) and P(B). That rho is then used with the LIVE
   leg prices, exactly like the frozen model, so each leg's own probability is still its market price. Only the
   dependence changes, and it is now specific to this game.
Anything the goals model cannot describe (props, corners, first half, other sports) keeps the frozen class rho.
"""
import numpy as np
from scipy.optimize import brentq, minimize
from scipy.special import ndtri
from scipy.stats import poisson
from rfqbot.corr import bvn_cdf, CorrTable

GMAX = 11                                   # goals 0..10 per team (P(11+) is negligible)
G1, G2 = np.meshgrid(np.arange(GMAX), np.arange(GMAX), indexing="ij")
FT_FAMILIES = {"moneyline", "totals", "spreads", "soccer_team_totals", "both_teams_to_score"}
PRIOR_TOTAL, PRIOR_W = 2.7, 0.002          # weak prior: ~2.7 goals a game, tiny weight


def event(mk):
    """Boolean matrix over final scores (g1, g2) for the market's outcome 0, or None if not a full-time score event."""
    f = mk.family
    if f not in FT_FAMILIES:
        return None
    if f == "moneyline":
        if mk.is_draw:
            return G1 == G2
        if mk.team == 1:
            return G1 > G2
        if mk.team == -1:
            return G2 > G1
        return None
    if f == "totals" and mk.line is not None:
        return (G1 + G2 > mk.line) == bool(mk.over)
    if f == "both_teams_to_score":
        return ((G1 > 0) & (G2 > 0)) == bool(mk.over)
    if f == "spreads" and mk.line is not None and mk.team in (1, -1):
        d = (G1 - G2) if mk.team == 1 else (G2 - G1)
        return d + mk.line > 0
    if f == "soccer_team_totals" and mk.line is not None and mk.team in (1, -1):
        g = G1 if mk.team == 1 else G2
        return (g > mk.line) == bool(mk.over)
    return None


def score_dist(l1, l2):
    return np.outer(poisson.pmf(np.arange(GMAX), l1), poisson.pmf(np.arange(GMAX), l2))


def fit_lambdas(anchors):
    """anchors: list of (event matrix for outcome 0, market price of outcome 0). Returns (l1, l2) or None."""
    if not anchors:
        return None
    E = np.array([a[0] for a in anchors], float)
    p = np.array([a[1] for a in anchors], float)

    def loss(x):
        l1, l2 = np.exp(x)
        P = score_dist(l1, l2)
        q = (E * P).sum(axis=(1, 2))
        return float(np.sum((q - p) ** 2) + PRIOR_W * ((l1 + l2 - PRIOR_TOTAL) ** 2 + (np.log(l1 / l2)) ** 2 * 0.1))

    r = minimize(loss, np.log([1.35, 1.35]), method="L-BFGS-B", bounds=[(np.log(0.05), np.log(6))] * 2)
    return tuple(np.exp(r.x)) if r.success or r.fun < 1e-2 else None


def implied_rho(EA, EB, P):
    """Copula rho that reproduces the goals model's P(A and B) given its P(A), P(B). EA/EB are side-adjusted events."""
    pa, pb, pab = (P * EA).sum(), (P * EB).sum(), (P * (EA & EB)).sum()
    if not (1e-6 < pa < 1 - 1e-6 and 1e-6 < pb < 1 - 1e-6):
        return None
    za, zb = ndtri(pa), ndtri(pb)
    f = lambda r: float(bvn_cdf(za, zb, r)) - pab
    lo, hi = -0.97, 0.97
    if f(lo) >= 0:
        return lo
    if f(hi) <= 0:
        return hi
    return brentq(f, lo, hi, xtol=1e-4)


class GoalsCorrTable(CorrTable):
    """CorrTable whose soccer full-time pairs get game-specific rho from the goals model.
    Needs live prices for the game's markets: state (rfqbot.state.MarketState) and the decision time `now`."""

    def __init__(self, table=None, scale=1.0, state=None, max_age_s=180):
        super().__init__(table, scale)
        self.state = state
        self.now = None
        self.max_age_ms = max_age_s * 1000
        self._games = None                 # game -> [(Market, clob token of outcome 0)]
        self._cache = {}                   # (game, minute) -> (l1, l2) or None
        self.used = 0                      # pairs priced with the goals model (reporting)

    def _index(self):
        if self._games is None:
            self._games = {}
            for pos, x in self.state.pos.items():
                mk, side, tok = x[0], x[1], x[2]
                if side == 0 and event(mk) is not None:
                    self._games.setdefault(mk.game, []).append((mk, tok))
        return self._games

    def lambdas(self, game):
        key = (game, None if self.now is None else self.now // 60_000)
        if key in self._cache:
            return self._cache[key]
        anchors = []
        for mk, tok in self._index().get(game, []):
            q = self.state.px.get(tok)
            if q is None or self.now is None or q[0] > self.now or self.now - q[0] > self.max_age_ms:
                continue
            if 0.02 < q[1] < 0.98:
                anchors.append((event(mk), q[1]))
        lam = fit_lambdas(anchors) if len(anchors) >= 2 else None
        self._cache[key] = lam
        if len(self._cache) > 20000:
            self._cache.clear()
        return lam

    def pair_rho(self, La, Lb, cls, sign):
        base = self.rho(cls, sign)
        if cls in (None, "nested", "duplicate", "contradiction") or La.mk.game != Lb.mk.game:
            return base
        ea, eb = event(La.mk), event(Lb.mk)
        if ea is None or eb is None or self.state is None:
            return base
        from rfqbot.legs import SOCCER_GAMES
        if La.mk.game not in SOCCER_GAMES and not La.mk.is_draw and not Lb.mk.is_draw:
            return base
        lam = self.lambdas(La.mk.game)
        if lam is None:
            return base
        P = score_dist(*lam)
        r = implied_rho(ea if La.side == 0 else ~ea, eb if Lb.side == 0 else ~eb, P)
        if r is None:
            return base
        self.used += 1
        return float(r), base[1]           # same uncertainty band as the frozen model: only the estimate changes

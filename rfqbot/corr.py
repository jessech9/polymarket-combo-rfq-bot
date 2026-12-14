"""Dependence model for combo legs.

Model: a Gaussian copula. Each leg i is the event {Z_i <= z_i} with z_i = Phi^-1(p_i) and Z ~ N(0, Sigma), so the
marginals are exactly the market prices and Sigma carries the dependence.

How Sigma is filled, pair by pair:
1. Different games: rho = 0. Games are independent; this is checked on history (pairs of games on the same day and
   league), see rfqbot/fitcorr.py.
2. Same game, structural relations (exact, not estimated):
   - same market, same side: duplicate leg; opposite sides: contradiction (P = 0)
   - same neg-risk group (mutually exclusive outcomes, e.g. "Man Utd win" and "Draw"): handled exactly in pricing.py
   - soccer exact score with legs that the final score decides: handled exactly in pricing.py
   - nested lines (Over 2.5 and Over 3.5 of the same total, same player/stat different line, same team spread
     different handicap): comonotone, rho = +/-0.98
3. Same game, statistical relations: rho by pair class, estimated by maximum likelihood on resolved games using
   pre-game prices and outcomes (rfqbot/fitcorr.py -> data/corr_table.json). The class encodes orientation, so the
   sign comes from the legs (e.g. Over x Over is +rho, Over x Under is -rho).
4. Same game, pairs we cannot orient (player prop x moneyline: we do not know the player's team): rho = 0 with a
   model-uncertainty band of +/-0.15 that the quote is charged for.
"""
import math
import numpy as np
from scipy.special import ndtr, ndtri, owens_t
from scipy.stats import multivariate_normal

SIDE_FAMS = {"moneyline", "spreads", "child_moneyline", "first_half_spreads", "first_half_moneyline",
             "tennis_set_handicap", "tennis_match_winner"}
GTOTAL_FAMS = {"totals", "first_half_totals", "second_half_totals", "total_corners", "both_teams_to_score",
               "both_teams_to_score_first_half", "tennis_match_totals", "soccer_first_half_total_corners"}
TTOTAL_FAMS = {"soccer_team_totals", "team_totals", "soccer_first_half_team_totals", "soccer_team_total_corners"}
NESTED_RHO = 0.98
UNORIENTED_BAND = 0.15
DEFAULT_SE = 0.10           # used when a class was not estimable


def kind(mk):
    if mk.player:
        return "prop"
    if mk.family in TTOTAL_FAMS and mk.team is not None:
        return "ttotal"
    if mk.family in GTOTAL_FAMS:
        return "gtotal"
    if mk.is_draw:
        return "draw"
    if mk.team is not None:
        return "side"
    return "other"


def orient(mk, side):
    """Side-adjusted orientation of a leg: (team sign, over sign). Leg on side 1 is the complement of outcome 0."""
    f = 1 if side == 0 else -1
    team = mk.team * f if mk.team is not None else None
    over = (1 if mk.over else -1) * f
    return team, over


def classify(a, b, pa, pb):
    """a, b = (Market, side); pa, pb = leg probabilities. Returns (cls, sign) or a structural tag.
    cls None means rho = 0 exactly (independent). 'unoriented' means rho = 0 with an uncertainty band."""
    (ma, sa), (mb, sb) = a, b
    if ma.id == mb.id:
        return ("duplicate" if sa == sb else "contradiction"), 0
    if ma.game != mb.game:
        return None, 0
    ka, kb = kind(ma), kind(mb)
    ta, oa = orient(ma, sa)
    tb, ob = orient(mb, sb)
    if ka > kb:                                           # canonical order so the table has one entry per pair
        (ka, ta, oa, pa, ma, sa), (kb, tb, ob, pb, mb, sb) = (kb, tb, ob, pb, mb, sb), (ka, ta, oa, pa, ma, sa)
    same_fam = ma.family == mb.family
    # nested lines: same quantity, different threshold
    if same_fam and ka == kb == "gtotal" and ma.line is not None and mb.line is not None:
        return "nested", oa * ob
    if same_fam and ka == kb == "side" and ma.family in ("spreads", "first_half_spreads", "tennis_set_handicap"):
        return "nested", ta * tb                          # same margin variable, different handicap
    if ka == kb == "prop" and ma.player == mb.player and ma.stat == mb.stat:
        return "nested", oa * ob
    if ka == kb == "ttotal" and same_fam and ma.team == mb.team:
        return "nested", oa * ob
    # statistical classes
    if ka == kb == "side":
        return "side_side", ta * tb
    if {ka, kb} == {"gtotal", "side"}:
        side_p = pa if ka == "side" else pb
        o = ob if kb == "gtotal" else oa
        return ("side_total_fav" if side_p >= 0.5 else "side_total_dog"), o
    if {ka, kb} == {"side", "ttotal"}:
        s_side, s_tt = (ta, mb) if ka == "side" else (tb, ma)
        tt_team = s_tt.team
        o = ob if kb == "ttotal" else oa
        return "side_teamtotal", (s_side * tt_team) * o
    if ka == kb == "gtotal":
        return "total_total", oa * ob
    if {ka, kb} == {"gtotal", "ttotal"}:
        return "teamtotal_total", oa * ob
    if ka == kb == "ttotal":
        return "teamtotal_teamtotal", oa * ob
    if {ka, kb} == {"gtotal", "prop"}:
        return "prop_total", oa * ob
    if ka == kb == "prop":
        return ("prop_same_player" if ma.player == mb.player else "prop_prop"), oa * ob
    if {ka, kb} == {"draw", "gtotal"}:
        d = (1 if (sa if ma.is_draw else sb) == 0 else -1)
        o = ob if kb == "gtotal" else oa
        return "draw_total", d * o
    return "unoriented", 0


# ---------- bivariate normal CDF, vectorized (Owen's T formula) ----------
def bvn_cdf(h, k, rho):
    """P(Z1 <= h, Z2 <= k) for standard bivariate normal with correlation rho. Vectorized."""
    h, k, rho = np.broadcast_arrays(np.asarray(h, float), np.asarray(k, float), np.asarray(rho, float))
    out = np.empty(h.shape)
    r = np.clip(rho, -0.999999, 0.999999)
    s = np.sqrt(1 - r * r)
    with np.errstate(divide="ignore", invalid="ignore"):
        hh = np.where(h == 0, 1e-12, h)
        kk = np.where(k == 0, 1e-12, k)
        a1 = (kk - r * hh) / (hh * s)
        a2 = (hh - r * kk) / (kk * s)
        beta = np.where((hh * kk > 0) | ((hh * kk == 0) & (hh + kk >= 0)), 0.0, 0.5)
        out = 0.5 * (ndtr(hh) + ndtr(kk)) - owens_t(hh, a1) - owens_t(kk, a2) - beta
    return np.clip(out, 0.0, np.minimum(ndtr(h), ndtr(k)))


def joint_prob(p, R):
    """P(all legs YES) under the Gaussian copula with marginals p and correlation matrix R."""
    p = np.clip(np.asarray(p, float), 1e-9, 1 - 1e-9)
    n = len(p)
    if n == 0:
        return 1.0
    if n == 1:
        return float(p[0])
    z = ndtri(p)
    if n == 2:
        return float(bvn_cdf(z[0], z[1], R[0][1]))
    if np.allclose(R, np.eye(n)):
        return float(np.prod(p))
    R = nearest_corr(np.asarray(R, float))
    np.random.seed(7)                     # the Genz QMC integrator draws from numpy's global RNG
    return float(multivariate_normal.cdf(z, mean=np.zeros(n), cov=R, allow_singular=True, maxpts=20000 * n,
                                         abseps=1e-6, releps=1e-4))


def nearest_corr(R, eps=1e-6):
    """Clip eigenvalues so a hand-built correlation matrix is valid (positive semi-definite, unit diagonal)."""
    w, V = np.linalg.eigh((R + R.T) / 2)
    if w.min() >= eps:
        return R
    w = np.maximum(w, eps)
    A = V @ np.diag(w) @ V.T
    d = np.sqrt(np.diag(A))
    return A / np.outer(d, d)


class CorrTable:
    """rho and its standard error per class, from data/corr_table.json (fitted by rfqbot/fitcorr.py)."""

    def __init__(self, table=None, scale=1.0):
        self.t = table or {}
        self.scale = scale

    def rho(self, cls, sign):
        """Returns (rho, band) for a classified pair. band = half-width of the model-uncertainty interval."""
        if cls is None:
            return 0.0, 0.0
        if cls == "nested":
            return NESTED_RHO * sign, 0.0
        if cls == "unoriented":
            return 0.0, UNORIENTED_BAND
        e = self.t.get(cls)
        if e is None or e.get("n_games", 0) < 30:
            return 0.0, UNORIENTED_BAND                  # class not estimable: no dependence, but charged for it
        r = max(-0.95, min(0.95, e["rho"] * self.scale))
        return r * sign, 2 * max(e.get("se", DEFAULT_SE), 0.02)

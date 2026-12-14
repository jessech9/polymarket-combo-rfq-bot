"""Unit tests for the pieces where a silent bug would distort every result.   python3 -m pytest -q"""
import math
import numpy as np
import pytest
from scipy.stats import multivariate_normal

from rfqbot.corr import bvn_cdf, joint_prob, classify, CorrTable, nearest_corr
from rfqbot.legs import Market, settles_from_score, SOCCER_GAMES
from rfqbot.pricing import Leg, fair_value, quote, Params
from rfqbot.risk import RiskBook, Limits, Position, combo_deltas


def mk(id, family="other", game="g1", team=None, over=False, line=None, negrisk=None, player=None, stat=None,
       score=None, is_draw=False):
    return Market(id=id, question=id, family=family, game=game, league="epl", teams=("a", "b"), team=team,
                  is_draw=is_draw, over=over, player=player, stat=stat, line=line, negrisk=negrisk, score=score,
                  sport_det=family in ("moneyline", "totals", "both_teams_to_score", "spreads", "soccer_team_totals",
                                       "soccer_exact_score"))


def leg(m, side, p, spread=0.01):
    return Leg(pos=m.id + str(side), mk=m, side=side, p=p, spread=spread, age_s=0)


# ---- copula math ----
def test_bvn_matches_scipy():
    rng = np.random.default_rng(1)
    for _ in range(300):
        h, k = rng.normal(size=2)
        r = rng.uniform(-0.95, 0.95)
        exact = multivariate_normal([0, 0], [[1, r], [r, 1]]).cdf([h, k])
        assert abs(bvn_cdf(h, k, r) - exact) < 1e-9


def test_joint_prob_independent_and_extremes():
    p = [0.3, 0.6, 0.8]
    assert joint_prob(p, np.eye(3)) == pytest.approx(0.3 * 0.6 * 0.8)
    # near-comonotone pair: P(both) -> min(p)
    R = np.array([[1, 0.999], [0.999, 1]])
    assert joint_prob([0.3, 0.6], R) == pytest.approx(0.3, abs=0.01)
    # 3 legs with correlation: matches scipy's integrator within tolerance
    R3 = np.array([[1, .4, .2], [.4, 1, .3], [.2, .3, 1]])
    from scipy.special import ndtri
    exact = multivariate_normal(np.zeros(3), R3).cdf(ndtri(np.array(p)))
    assert joint_prob(p, R3) == pytest.approx(exact, abs=2e-4)


def test_nearest_corr_is_valid():
    R = np.array([[1, .9, -.9], [.9, 1, .9], [-.9, .9, 1]])     # not positive definite
    A = nearest_corr(R)
    assert np.all(np.linalg.eigvalsh(A) > 0)
    assert np.allclose(np.diag(A), 1)


# ---- classification ----
def test_classify_orientation():
    ml_a = mk("ml_a", "moneyline", team=1)
    over = mk("ov", "totals", over=True, line=2.5)
    over35 = mk("ov35", "totals", over=True, line=3.5)
    other_game = mk("x", "totals", game="g2", over=True, line=2.5)
    assert classify((ml_a, 0), (other_game, 0), .5, .5) == (None, 0)                 # different games
    assert classify((over, 0), (over35, 0), .5, .3) == ("nested", 1)                 # same total, two lines
    assert classify((over, 0), (over35, 1), .5, .7) == ("nested", -1)                # Over 2.5 vs Under 3.5
    cls, s = classify((ml_a, 0), (over, 0), 0.6, 0.5)
    assert cls == "side_total_fav" and s == 1
    cls, s = classify((ml_a, 0), (over, 1), 0.6, 0.5)                                # Under flips the sign
    assert cls == "side_total_fav" and s == -1
    assert classify((ml_a, 0), (ml_a, 1), .5, .5)[0] == "contradiction"


# ---- structural pricing ----
def test_exclusive_group_yes_yes_is_zero_and_no_no_exact():
    SOCCER_GAMES.add("g1")
    a = mk("win_a", "moneyline", team=1, negrisk="G")
    d = mk("draw", "moneyline", is_draw=True, negrisk="G")
    t = CorrTable({})
    f = fair_value([leg(a, 0, 0.5), leg(d, 0, 0.3)], t)
    assert f.fair == 0 and f.reject
    # NO on both: P(neither) = 1 - 0.5 - 0.3 = 0.2 exactly (not 0.5 * 0.7)
    f = fair_value([leg(a, 1, 0.5), leg(d, 1, 0.7)], t)
    assert f.fair == pytest.approx(0.2)
    # YES on one, NO on the other: the YES implies the NO
    f = fair_value([leg(a, 0, 0.5), leg(d, 1, 0.7)], t)
    assert f.fair == pytest.approx(0.5)


def test_exact_score_decides_other_legs():
    SOCCER_GAMES.add("g1")
    es = mk("es21", "soccer_exact_score", score=(2, 1))
    ml = mk("ml_a", "moneyline", team=1)
    ov = mk("ov25", "totals", over=True, line=2.5)
    btts = mk("btts", "both_teams_to_score", over=True)
    t = CorrTable({})
    f = fair_value([leg(es, 0, 0.08), leg(ml, 0, 0.5), leg(ov, 0, 0.5), leg(btts, 0, 0.5)], t)
    assert f.fair == pytest.approx(0.08)                                  # 2-1 implies team a wins, over 2.5, BTTS
    f = fair_value([leg(es, 0, 0.08), leg(ov, 1, 0.5)], t)                # 2-1 and Under 2.5: impossible
    assert f.fair == 0
    assert settles_from_score(mk("sp", "spreads", team=1, line=-1.5), 0, 3, 1) is True
    assert settles_from_score(mk("sp", "spreads", team=1, line=-1.5), 0, 2, 1) is False


def test_cross_game_is_product():
    t = CorrTable({"side_total_fav": {"rho": 0.3, "se": 0.05, "n_games": 500}})
    a = mk("a", "moneyline", game="g1", team=1)
    b = mk("b", "totals", game="g2", over=True, line=2.5)
    f = fair_value([leg(a, 0, 0.6), leg(b, 0, 0.5)], t)
    assert f.fair == pytest.approx(0.3)


def test_positive_correlation_raises_joint():
    t = CorrTable({"side_total_fav": {"rho": 0.3, "se": 0.05, "n_games": 500}})
    a = mk("a", "moneyline", game="g9", team=1)
    b = mk("b", "totals", game="g9", over=True, line=2.5)
    f = fair_value([leg(a, 0, 0.6), leg(b, 0, 0.5)], t)
    assert f.fair > 0.3 and f.lo <= f.fair <= f.hi
    t0 = CorrTable(t.t, scale=0.0)
    assert fair_value([leg(a, 0, 0.6), leg(b, 0, 0.5)], t0).fair == pytest.approx(0.3)


def test_quote_sides_and_items():
    a = mk("a", "moneyline", game="g1", team=1)
    b = mk("b", "totals", game="g2", over=True, line=2.5)
    legs = [leg(a, 0, 0.6, 0.02), leg(b, 0, 0.5, 0.02)]
    f = fair_value(legs, CorrTable({}))
    ask, items = quote(f, legs, "BUY", 100, Params())
    bid, _ = quote(f, legs, "SELL", 100, Params())
    assert bid < f.fair < ask
    names = [x[0] for x in items]
    assert "base edge" in names and "leg spreads" in names
    wide, _ = quote(f, legs, "BUY", 100, Params(), risk_widen=2.0)
    assert wide > ask


# ---- risk ----
def test_risk_limits_reduce_and_reject():
    rb = RiskBook(Limits(game_frac=0.01))                          # $500 per game
    d = {"m1": -1.0}
    a = rb.assess(("g1",), d, 0.8, "c1", 1000, 0.2, None)        # wants $800 max loss on g1
    assert a["action"] == "quote" and a["shares"] == pytest.approx(500 / 0.8, rel=1e-6)
    assert "reduced" in a["reason"]
    pos = Position(rfq_id="r1", condition_id="c1", t_ms=0, direction="short", shares=a["shares"], price=0.2,
                   fair=0.2, legs=[("p", "m1", 0, 0.2, "g1")], n_legs=1, max_loss=500, games=("g1",),
                   deltas=combo_deltas([("p", "m1", 0, 0.2, "g1")], 0.2, a["shares"], "short"))
    rb.on_fill(pos)
    a2 = rb.assess(("g1",), d, 0.8, "c2", 10, 0.2, None)
    assert a2["action"] == "reject"
    # a trade in the other direction reduces exposure and is allowed
    a3 = rb.assess(("g1",), {"m1": +1.0}, 0.2, "c1", 10, 0.2, None)
    assert a3["action"] == "quote" and a3["reduces"]


def test_widen_grows_with_utilization():
    rb = RiskBook()
    w1 = rb.assess(("g",), {"m": -1.0}, 0.5, "c", 10, 0.5, None)["widen"]
    w2 = rb.assess(("g",), {"m": -1.0}, 0.5, "c", 1500, 0.5, None)["widen"]
    assert w2 > w1 >= 1.0


def test_settlement_pnl():
    rb = RiskBook()
    pos = Position(rfq_id="r", condition_id="c", t_ms=0, direction="short", shares=100, price=0.25, fair=0.2,
                   legs=[], n_legs=2, max_loss=75, games=("g",), deltas={})
    rb.on_fill(pos)
    assert rb.collateral == 75
    assert rb.settle("r", False) == pytest.approx(25.0)          # combo lost: keep the premium
    assert rb.collateral == 0
    pos2 = Position(rfq_id="r2", condition_id="c", t_ms=0, direction="long", shares=100, price=0.25, fair=0.3,
                    legs=[], n_legs=2, max_loss=25, games=("g",), deltas={})
    rb.on_fill(pos2)
    assert rb.settle("r2", True) == pytest.approx(75.0)


def test_start_ms_parses_gamma_formats():
    from types import SimpleNamespace
    from rfqbot.bot import start_ms
    a = SimpleNamespace(id="t1", start="2026-12-08 20:00:00+00")
    b = SimpleNamespace(id="t2", start="2026-12-08T20:00:00Z")
    c = SimpleNamespace(id="t3", start=None)
    assert start_ms(a) == start_ms(b) == 1796760000000
    assert start_ms(c) is None


def test_goals_model_matches_prices_and_joint():
    from types import SimpleNamespace as S
    import numpy as np
    from rfqbot import goals
    from rfqbot.corr import bvn_cdf
    from scipy.special import ndtri
    win = S(family="moneyline", is_draw=False, team=1, line=None, over=False)
    o25 = S(family="totals", is_draw=False, team=None, line=2.5, over=True)
    lam = goals.fit_lambdas([(goals.event(win), 0.6), (goals.event(o25), 0.5)])
    P = goals.score_dist(*lam)
    ew, eo = goals.event(win), goals.event(o25)
    assert abs((P * ew).sum() - 0.6) < 0.01 and abs((P * eo).sum() - 0.5) < 0.01   # fitted to the prices
    r = goals.implied_rho(ew, eo, P)
    # the copula with that rho reproduces the goals model's joint probability
    assert abs(bvn_cdf(ndtri((P * ew).sum()), ndtri((P * eo).sum()), r) - (P * (ew & eo)).sum()) < 1e-3
    assert r > 0.2                                                                # favourite winning -> more goals
    # a heavier favourite makes win and over more dependent
    lam2 = goals.fit_lambdas([(ew, 0.8), (eo, 0.6)])
    assert goals.implied_rho(ew, eo, goals.score_dist(*lam2)) > r


def test_goals_events():
    from types import SimpleNamespace as S
    from rfqbot import goals
    sp = S(family="spreads", is_draw=False, team=-1, line=1.5, over=False)        # team 2 +1.5
    e = goals.event(sp)
    assert e[1, 0] and e[2, 1] and e[0, 3]      # team 2 +1.5 covers a one-goal loss (1-0, 2-1) and a win (0-3)
    assert not e[3, 1]                          # ... but not a two-goal loss


def test_settle_does_not_double_count_mark():
    """audit #1: a settled position's mark-to-market must leave mtm when its P&L enters cash."""
    rb = RiskBook()
    pos = Position(rfq_id="r", condition_id="c", t_ms=0, direction="short", shares=100, price=0.30, fair=0.25,
                   legs=[], n_legs=2, max_loss=70, games=("g",), deltas={})
    rb.on_fill(pos)
    rb.mark({"r": 0.0})                     # combo now worth 0: short is +30 on the mark
    assert rb.equity() == pytest.approx(rb.capital + 30)
    rb.settle("r", False)                   # it lost: +30 realized
    assert rb.equity() == pytest.approx(rb.capital + 30)


def test_reducing_trade_cannot_overshoot_market_limit():
    """audit #3: a risk-reducing trade may flip the delta at most to the opposite limit."""
    rb = RiskBook()
    rb.market_delta["m"] = -200.0
    a = rb.assess(("g",), {"m": +1.0}, 0.5, "c", 50_000, 0.5, None)
    assert a["action"] == "quote" and a["reduces"]
    lim = rb.L.market_delta_frac * rb.equity()
    assert -200 + a["shares"] * 1.0 <= lim + 1e-6


def test_unweighted_quotes_do_not_enter_pending():
    """audit #4: RFQs replayed only because they traded (weight 0) must not inform the risk book."""
    rb = RiskBook()
    rb.on_quote("a", 10, 50.0, ("g",), weight=0.0)
    assert not rb.pending and rb.n_quotes == 0
    rb.on_quote("b", 10, 50.0, ("g",), weight=200.0)
    assert rb.pending_game["g"] == pytest.approx(10_000) and rb.n_quotes == 200


def test_ticket_size_alone_does_not_widen():
    # empty book, a ticket that fills the $500 per-combo limit: it is size-capped, but not widened 2.5x for its own size
    rb = RiskBook()
    a = rb.assess(("g1",), {"m1": -0.5}, 0.5, "c1", 2000.0, 0.5, None)
    assert a["action"] == "quote" and a["shares"] == pytest.approx(1000.0)   # $500 / $0.50 per share
    assert a["widen"] < 1.2

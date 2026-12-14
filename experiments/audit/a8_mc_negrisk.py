"""report.correlated_exposure: mutually exclusive outcomes are not exclusive in the Monte Carlo."""
from rfqbot.legs import Market
from rfqbot.corr import classify, CorrTable, bvn_cdf
from scipy.special import ndtri
import json
T = CorrTable(json.load(open("data/corr_table.json")))
def m(i, **k):
    d = dict(id=i, question=i, family="moneyline", game="g", league="epl", teams=("a", "b"), team=None, is_draw=False,
             over=False, player=None, stat=None, line=None, negrisk="G", score=None, sport_det=True)
    d.update(k); return Market(**d)
A, B = m("A", team=1), m("B", team=-1)
cls, s = classify((A, 0), (B, 0), 0.45, 0.30); r, _ = T.rho(cls, s)
print("A win x B win:", cls, r, "P(both) in MC =", float(bvn_cdf(ndtri(0.45), ndtri(0.30), r)), "(true 0)")
E1, E2 = m("1-0", family="soccer_exact_score", score=(1, 0)), m("2-1", family="soccer_exact_score", score=(2, 1))
cls, s = classify((E1, 0), (E2, 0), 0.12, 0.09); r, _ = T.rho(cls, s)
print("exact 1-0 x exact 2-1:", cls, r, "P(both) in MC =", 0.12 * 0.09, "(true 0)")

import numpy as np
from scipy.stats import multivariate_normal
from rfqbot.corr import bvn_cdf, joint_prob
worst = 0
for h in (0.0, -0.0, 0.3, -0.7):
    for k in (0.0, 0.5, -1.2):
        for r in (-0.9, -0.3, 0.0, 0.4, 0.98, -0.98):
            e = multivariate_normal([0, 0], [[1, r], [r, 1]]).cdf([h, k])
            worst = max(worst, abs(float(bvn_cdf(h, k, r)) - e))
print("max abs error incl. h or k = 0:", worst)
# 3+ legs: Genz QMC accuracy for a near-nested pair (rho 0.98) plus a third leg
from scipy.special import ndtri
p = np.array([0.5, 0.4, 0.3]); R = np.array([[1, .98, .3], [.98, 1, .3], [.3, .3, 1]])
rng = np.random.default_rng(0); Z = rng.multivariate_normal(np.zeros(3), R, size=4_000_000)
mc = float(np.mean(np.all(Z <= ndtri(p), axis=1)))
print("joint_prob", joint_prob(p, R), "MC", mc)

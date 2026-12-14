"""Bivariate copula values C(u, v; param) for the families compared in run.py, vectorized.

P11 = P(U1 <= p1, U2 <= p2) = C(p1, p2). Every family is parametrized by one dependence parameter `a` in (-1, 1),
already multiplied by the pair's orientation sign:
  gauss, t{nu}:      a = copula correlation rho
  frank:             a = Kendall's tau (theta from tau by inversion); symmetric, no tail dependence
  clayton:           a = Kendall's tau; lower-tail dependence (both legs YES together, since YES = {U <= p})
  sclayton:          survival Clayton, a = Kendall's tau; upper-tail dependence (both legs NO together)
For the one-sided families (Clayton, survival Clayton), negative a uses the 90-degree rotation
C(u, v) = u - C+(u, 1 - v; |a|).
"""
import numpy as np
from scipy.special import ndtri, stdtrit
from scipy import integrate
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from rfqbot.corr import bvn_cdf  # noqa: E402


def bvt_cdf(h, k, rho, nu):
    """P(T1 <= h, T2 <= k) for the standard bivariate Student t with integer nu degrees of freedom and correlation rho.
    Dunnett & Sobel (1964) closed form as implemented in Genz's BVTL (mvtdst.f). Vectorized over h, k, rho."""
    nu = int(nu)
    h, k, r = np.broadcast_arrays(np.asarray(h, float), np.asarray(k, float), np.asarray(rho, float))
    r = np.clip(r, -0.999999, 0.999999)
    snu = np.sqrt(nu)
    ors = 1 - r * r
    hrk, krh = h - r * k, k - r * h
    xnhk = hrk ** 2 / (hrk ** 2 + ors * (nu + k ** 2))
    xnkh = krh ** 2 / (krh ** 2 + ors * (nu + h ** 2))
    hs = np.where(hrk < 0, -1.0, 1.0)
    ks = np.where(krh < 0, -1.0, 1.0)
    if nu % 2 == 0:
        bvt = np.arctan2(np.sqrt(ors), -r) / (2 * np.pi)
        gmph = h / np.sqrt(16 * (nu + h ** 2))
        gmpk = k / np.sqrt(16 * (nu + k ** 2))
        btnckh = 2 * np.arctan2(np.sqrt(xnkh), np.sqrt(1 - xnkh)) / np.pi
        btpdkh = 2 * np.sqrt(xnkh * (1 - xnkh)) / np.pi
        btnchk = 2 * np.arctan2(np.sqrt(xnhk), np.sqrt(1 - xnhk)) / np.pi
        btpdhk = 2 * np.sqrt(xnhk * (1 - xnhk)) / np.pi
        for j in range(1, nu // 2 + 1):
            bvt = bvt + gmph * (1 + ks * btnckh) + gmpk * (1 + hs * btnchk)
            btnckh = btnckh + btpdkh
            btpdkh = 2 * j * btpdkh * (1 - xnkh) / (2 * j + 1)
            btnchk = btnchk + btpdhk
            btpdhk = 2 * j * btpdhk * (1 - xnhk) / (2 * j + 1)
            gmph = gmph * (2 * j - 1) / (2 * j * (1 + h ** 2 / nu))
            gmpk = gmpk * (2 * j - 1) / (2 * j * (1 + k ** 2 / nu))
    else:
        qhrk = np.sqrt(h ** 2 + k ** 2 - 2 * r * h * k + nu * ors)
        hkrn = h * k + r * nu
        hkn = h * k - nu
        hpk = h + k
        bvt = np.arctan2(-snu * (hkn * qhrk + hpk * hkrn), hkn * hkrn - nu * hpk * qhrk) / (2 * np.pi)
        bvt = np.where(bvt < -1e-15, bvt + 1, bvt)
        gmph = h / (2 * np.pi * snu * (1 + h ** 2 / nu))
        gmpk = k / (2 * np.pi * snu * (1 + k ** 2 / nu))
        btnckh = np.sqrt(xnkh); btpdkh = btnckh.copy()
        btnchk = np.sqrt(xnhk); btpdhk = btnchk.copy()
        for j in range(1, (nu - 1) // 2 + 1):
            bvt = bvt + gmph * (1 + ks * btnckh) + gmpk * (1 + hs * btnchk)
            btpdkh = (2 * j - 1) * btpdkh * (1 - xnkh) / (2 * j)
            btnckh = btnckh + btpdkh
            btpdhk = (2 * j - 1) * btpdhk * (1 - xnhk) / (2 * j)
            btnchk = btnchk + btpdhk
            gmph = gmph * 2 * j / ((2 * j + 1) * (1 + h ** 2 / nu))
            gmpk = gmpk * 2 * j / ((2 * j + 1) * (1 + k ** 2 / nu))
    return bvt


# ---------- Archimedean ----------
def _frank_tau(theta):
    if abs(theta) < 1e-8:
        return 0.0
    d1 = integrate.quad(lambda t: t / np.expm1(t) if t != 0 else 1.0, 0, abs(theta))[0] / abs(theta)
    tau = 1 - 4 / abs(theta) * (1 - d1)
    return np.sign(theta) * tau


_TH = np.concatenate([np.linspace(1e-6, 5, 200), np.linspace(5.05, 200, 800)])
_TAU = np.array([_frank_tau(t) for t in _TH])


def frank_theta(tau):
    tau = np.asarray(tau, float)
    return np.sign(tau) * np.interp(np.abs(tau), _TAU, _TH)


def frank(u, v, tau):
    th = frank_theta(tau)
    th = np.where(np.abs(th) < 1e-6, 1e-6, th)
    num = np.expm1(-th * u) * np.expm1(-th * v)
    return -np.log1p(num / np.expm1(-th)) / th


def _clayton_pos(u, v, tau):
    th = 2 * tau / (1 - tau)
    th = np.maximum(th, 1e-8)
    with np.errstate(over="ignore"):
        x = u ** (-th) + v ** (-th) - 1
    return np.where(tau < 1e-6, u * v, np.maximum(x, 1.0) ** (-1 / th))


def _one_sided(cpos, u, v, a):
    u, v, a = np.broadcast_arrays(np.asarray(u, float), np.asarray(v, float), np.asarray(a, float))
    pos = cpos(u, v, np.abs(a))
    neg = u - cpos(u, 1 - v, np.abs(a))
    return np.where(a >= 0, pos, neg)


def clayton(u, v, a):
    return _one_sided(_clayton_pos, u, v, a)


def sclayton(u, v, a):
    return _one_sided(lambda u, v, t: u + v - 1 + _clayton_pos(1 - u, 1 - v, t), u, v, a)


def p11(fam, p1, p2, a):
    """Joint YES probability for family `fam` ('gauss', 't3', 't5', ..., 'frank', 'clayton', 'sclayton')."""
    if fam == "gauss":
        out = bvn_cdf(ndtri(p1), ndtri(p2), a)
    elif fam.startswith("t"):
        nu = int(fam[1:])
        out = bvt_cdf(stdtrit(nu, p1), stdtrit(nu, p2), a, nu)
    elif fam == "frank":
        out = frank(p1, p2, a)
    elif fam == "clayton":
        out = clayton(p1, p2, a)
    elif fam == "sclayton":
        out = sclayton(p1, p2, a)
    else:
        raise ValueError(fam)
    # Frechet bounds
    return np.clip(out, np.maximum(p1 + p2 - 1, 0.0), np.minimum(p1, p2))


def verify():
    """Check bvt_cdf against scipy.stats.multivariate_t.cdf and the Archimedean copulas against basic identities."""
    from scipy.stats import multivariate_t
    rng = np.random.default_rng(0)
    worst = 0.0
    rows = []
    for nu in (1, 2, 3, 4, 5, 7, 10, 30):
        for _ in range(4):
            h, k = rng.uniform(-3, 3, 2)
            r = rng.uniform(-0.95, 0.95)
            mine = float(bvt_cdf(h, k, r, nu))
            ref = float(multivariate_t(loc=[0, 0], shape=[[1, r], [r, 1]], df=nu, seed=1).cdf(
                [h, k], maxpts=1_000_000))
            worst = max(worst, abs(mine - ref))
            rows.append((nu, h, k, r, mine, ref))
    # t copula -> Gaussian as nu grows; independence at a = 0 for every family; Frank tau inversion
    u, v = rng.uniform(0.03, 0.97, (2, 1000))
    ind = max(float(np.max(np.abs(p11(f, u, v, 0.0) - u * v))) for f in ("frank", "clayton", "sclayton", "gauss"))  # t at rho=0 is NOT independence
    tconv = float(np.max(np.abs(p11("t200", u, v, 0.4) - p11("gauss", u, v, 0.4))))
    frank_inv = float(np.max(np.abs([_frank_tau(frank_theta(t)) - t for t in (-0.6, -0.2, 0.1, 0.3, 0.7)])))
    return worst, rows, ind, tconv, frank_inv


if __name__ == "__main__":
    w, rows, ind, tc, fi = verify()
    for r in rows[:10]:
        print(r)
    print("max |bvt - scipy| =", w, " max |C(u,v;0)-uv| =", ind, " t200 vs gauss =", tc, " frank inversion err =", fi)

"""Inventory and risk manager ($50,000 starting capital).

What is tracked
- Positions (executed): one per filled RFQ. We are SHORT the combo's YES when the requester buys, LONG when they sell.
  Max loss: short (1 - price) x shares, long price x shares. Collateral locked = max loss.
- Pending (quoted, not yet expired or filled): every live quote until its acceptance window closes (submission
  deadline + 10 s). Gross pending max loss is tracked per game and in total. For limits it is counted at the observed
  acceptance rate (fills / quotes, online), because thousands of quotes are live at once and only a few fill; per
  game the rate is multiplied by BURST (acceptances cluster: news on a game makes many requesters accept at once).
- Exposure is aggregated three ways:
  * per market (leg): dollar delta = change in book value for a +1.00 move in the market's YES probability.
    For a combo with fair F, dF/dp_leg ~= F / p_leg (exact under independence, used as the sensitivity);
    a NO-side leg has the opposite sign on the market's YES.
  * per game (event): gross max loss of all positions with a leg in that game. Same-game legs move together, so
    the game is the unit of correlated risk.
  * portfolio: collateral used, equity (cash + mark-to-market), drawdown, and a Monte Carlo loss distribution that
    uses the same copula as pricing (rfqbot/report.py) to measure correlated exposure.

How quotes respond to inventory (assess())
- Utilization u = exposure / limit for: collateral, each game touched, each market touched, the same combo.
- reject  if a limit is already full and the trade would add to it, or if drawdown passes the stop level;
- reduce  size so that no limit is exceeded after the trade (a partial quote);
- widen   edge x (1 + widen_k * u_post^2), so quotes get wider as limits fill up;
- skew    shift the price by skew_k * (existing same-direction market exposure / limit) of fair: more expensive when
          the trade adds to what we already hold, cheaper (down to a floor) when it reduces it.
"""
from dataclasses import dataclass, field
import math

CAPITAL = 50_000.0
BURST = 20.0


@dataclass
class Limits:
    collateral_frac: float = 0.60    # max collateral (sum of max losses) as a share of equity
    game_frac: float = 0.04          # max gross max loss on one game  ($2,000 at $50k)
    market_delta_frac: float = 0.03  # max |dollar delta| per market    ($1,500 per 1.00 prob, i.e. $15 per 1 pt)
    combo_frac: float = 0.01         # max max-loss on one combo        ($500)
    pending_game_frac: float = 0.02  # max expected pending max loss on one game (gross x BURST x acceptance rate)
    widen_k: float = 1.5
    skew_k: float = 0.05             # skew at full utilization, as a fraction of fair
    skew_floor: float = -0.02        # most we improve a risk-reducing price, fraction of fair
    dd_widen: float = 0.10           # from this drawdown, edges widen linearly ...
    dd_stop: float = 0.20            # ... and at this drawdown the bot stops opening risk
    min_notional: float = 1.0        # smaller quotes are not worth sending


@dataclass
class Position:
    rfq_id: str
    condition_id: str
    t_ms: int
    direction: str                   # 'short' (we sold YES) or 'long'
    shares: float
    price: float
    fair: float
    legs: list                       # [(pos, market id, side, p_leg_at_entry, game)]
    n_legs: int
    max_loss: float
    games: tuple
    deltas: dict                     # market id -> dollar delta on that market's YES at entry
    tag: dict = field(default_factory=dict)   # reporting fields (market type, combo size, ...)
    settled: bool = False
    pnl: float = 0.0
    mark: float = 0.0                # this position's share of RiskBook.mtm at the last mark


def combo_deltas(legs, fair, shares, direction):
    """Dollar delta per market YES. legs: [(pos, market, side, p_leg, game)]."""
    sgn = -1.0 if direction == "short" else 1.0
    d = {}
    for _, m, side, p, _ in legs:
        s = fair / max(p, 1e-6) * (1 if side == 0 else -1)
        d[m] = d.get(m, 0.0) + sgn * shares * s
    return d


class RiskBook:
    def __init__(self, limits: Limits = None, capital=CAPITAL):
        self.L = limits or Limits()
        self.capital = capital
        self.cash_pnl = 0.0                 # realized P&L
        self.positions = {}                 # rfq_id -> Position (open)
        self.closed = []
        self.collateral = 0.0
        self.game_ml = {}
        self.market_delta = {}
        self.combo_ml = {}
        self.pending = {}                   # rfq_id -> (expire_ms, max_loss, games)
        self.pending_game = {}
        self.n_quotes = 0
        self.n_fills = 0
        self.peak_equity = capital
        self.mtm = 0.0                      # unrealized P&L, refreshed by the replay

    # ---- state ----
    def equity(self):
        return self.capital + self.cash_pnl + self.mtm

    def drawdown(self):
        e = self.equity()
        self.peak_equity = max(self.peak_equity, e)
        return 1 - e / self.peak_equity

    def accept_rate(self):
        return (self.n_fills + 1) / (self.n_quotes + 100)    # smoothed

    def pending_expected(self):
        return sum(x[1] for x in self.pending.values()) * self.accept_rate()

    def expire_pending(self, now_ms):
        for k in [k for k, v in self.pending.items() if v[0] <= now_ms]:
            self._drop_pending(k)

    def _drop_pending(self, k):
        exp, ml, games = self.pending.pop(k)
        for g in games:
            self.pending_game[g] = self.pending_game.get(g, 0.0) - ml

    # ---- decisions ----
    def assess(self, games, deltas_per_share, ml_per_share, condition_id, shares_req, fair, legs_markets):
        """Returns dict(action='quote'|'reject', shares, widen, skew, reason, util)."""
        L, eq = self.L, max(self.equity(), 1.0)
        dd = self.drawdown()
        lim_coll = L.collateral_frac * eq
        lim_game = L.game_frac * eq
        lim_mkt = L.market_delta_frac * eq
        lim_combo = L.combo_frac * eq
        lim_pg = L.pending_game_frac * eq

        # does this trade reduce exposure on every market it touches?
        reduces = all(self.market_delta.get(m, 0.0) * d < 0 for m, d in deltas_per_share.items()) \
            and len(deltas_per_share) > 0
        if dd >= L.dd_stop and not reduces:
            return {"action": "reject", "reason": f"drawdown stop ({100 * dd:.1f}% from peak)"}

        # max shares allowed by each limit (only limits the trade adds to)
        caps = {}
        # Risk-reducing trades (opposite sign to our delta on every market they touch) get a better price (skew) and
        # pass the drawdown stop. Limits still apply, except that the GROSS game and combo limits may go to 2x:
        # offsetting positions add gross max loss even though they lower net exposure. The market cap below still
        # stops a "reducing" trade from overshooting to the opposite limit.
        if reduces:
            lim_game, lim_combo = 2 * lim_game, 2 * lim_combo
        room = lim_coll - self.collateral - self.pending_expected()
        caps["collateral"] = room / ml_per_share if ml_per_share > 0 else math.inf
        for g in games:
            caps[f"game"] = min(caps.get("game", math.inf), (lim_game - self.game_ml.get(g, 0.0)) / ml_per_share)
            pend = self.pending_game.get(g, 0.0) * min(1.0, BURST * self.accept_rate())
            caps["pending game"] = min(caps.get("pending game", math.inf),
                                       (lim_pg - pend) / (ml_per_share * min(1.0, BURST * self.accept_rate())))
        caps["combo"] = (lim_combo - self.combo_ml.get(condition_id, 0.0)) / ml_per_share
        for m, d in deltas_per_share.items():
            if d == 0:
                continue
            cur = self.market_delta.get(m, 0.0)
            M = max(lim_mkt, abs(cur))              # never end above the limit (or above today's level if already over)
            n = (M - math.copysign(1, d) * cur) / abs(d)   # largest n with |cur + n d| <= M
            caps["market"] = min(caps.get("market", math.inf), n)
        binding = min(caps, key=caps.get) if caps else None
        n_max = max(0.0, min(caps.values())) if caps else shares_req
        shares = min(shares_req, n_max)
        if shares_req * ml_per_share < L.min_notional * 0.25:
            return {"action": "reject", "reason": "request below minimum size", "util": 0.0}
        if shares * ml_per_share < L.min_notional * 0.25 or shares <= 0:
            return {"action": "reject", "reason": f"limit full: {binding}", "util": 1.0}

        # utilization after the trade (for widening)
        u = []
        u.append((self.collateral + self.pending_expected() + shares * ml_per_share) / lim_coll)
        for g in games:
            u.append((self.game_ml.get(g, 0.0) + shares * ml_per_share) / lim_game)
        # the combo limit is a hard size cap only: on a new combo its utilization is just this ticket's size, which the
        # pricer already charges for (size item); counting it here widened every $400+ ticket 2.5x on an empty book.
        # Existing exposure to the same combo still widens.
        if self.combo_ml.get(condition_id, 0.0) > 0:
            u.append((self.combo_ml[condition_id] + shares * ml_per_share) / lim_combo)
        sk = []
        for m, d in deltas_per_share.items():
            cur = self.market_delta.get(m, 0.0)
            u.append(abs(cur + shares * d) / lim_mkt)
            sk.append(max(-1.0, min(1.0, cur / lim_mkt)) * (1 if d > 0 else -1))
        u_post = max(u)
        widen = 1 + L.widen_k * min(u_post, 1.0) ** 2
        if dd > L.dd_widen:
            widen *= 1 + (dd - L.dd_widen) / (L.dd_stop - L.dd_widen)
        skew = L.skew_k * (sum(sk) / len(sk) if sk else 0.0)
        skew = max(L.skew_floor, skew)
        reason = "full size" if shares >= shares_req else f"size reduced by {binding} limit"
        return {"action": "quote", "shares": shares, "widen": widen, "skew": skew, "reason": reason,
                "util": u_post, "reduces": reduces}

    # ---- events ----
    def on_quote(self, rfq_id, expire_ms, max_loss, games, weight=1.0):
        """weight: how many real quotes this one stands for. Live: 1. Replay: 1/sample for the random sample of RFQs,
        0 for RFQs replayed only because they traded (counting those would tell the risk book which RFQs will trade)."""
        if weight <= 0:
            return
        self.n_quotes += weight
        self.pending[rfq_id] = (expire_ms, max_loss * weight, games)
        for g in games:
            self.pending_game[g] = self.pending_game.get(g, 0.0) + max_loss * weight

    def on_fill(self, pos: Position):
        if pos.rfq_id in self.pending:
            self._drop_pending(pos.rfq_id)
        self.n_fills += 1
        self.positions[pos.rfq_id] = pos
        self._apply(pos, +1)
        # premium: short receives price x shares now, long pays it; settlement pays 1 per share to YES holder
        self.cash_pnl += 0.0      # P&L is booked at settlement; MTM covers the interim

    def _apply(self, pos, k):
        self.collateral += k * pos.max_loss
        for g in pos.games:
            self.game_ml[g] = self.game_ml.get(g, 0.0) + k * pos.max_loss
        self.combo_ml[pos.condition_id] = self.combo_ml.get(pos.condition_id, 0.0) + k * pos.max_loss
        for m, d in pos.deltas.items():
            self.market_delta[m] = self.market_delta.get(m, 0.0) + k * d

    def settle(self, rfq_id, combo_won):
        """combo_won: True/False, or None for void (refund)."""
        pos = self.positions.pop(rfq_id)
        if combo_won is None:
            pnl = 0.0
        elif pos.direction == "short":
            pnl = pos.shares * (pos.price - (1.0 if combo_won else 0.0))
        else:
            pnl = pos.shares * ((1.0 if combo_won else 0.0) - pos.price)
        pos.settled, pos.pnl = True, pnl
        self.cash_pnl += pnl
        self.mtm -= pos.mark            # its mark-to-market is now realized: don't count it twice
        self._apply(pos, -1)
        self.closed.append(pos)
        return pnl

    def mark(self, fair_now):
        """fair_now: rfq_id -> current combo fair (or None to keep entry fair). Sets self.mtm."""
        m = 0.0
        for k, pos in self.positions.items():
            f = fair_now.get(k)
            f = pos.fair if f is None else f
            pos.mark = pos.shares * ((pos.price - f) if pos.direction == "short" else (f - pos.price))
            m += pos.mark
        self.mtm = m
        return m

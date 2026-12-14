"""Point-in-time market state for replay: leg metadata + the latest price snapshot at or before 'now'.

Only information with a timestamp <= the current replay time is visible:
- price snapshots are applied in time order (apply_snapshot), and leg() reads the latest one;
- leg metadata (Gamma record) is static description (question, teams, line), not prices or results. Its Gamma best
  bid/ask is used as a fallback price only if it was fetched before 'now'.
"""
import json
import pandas as pd
from rfqbot.legs import Market, SOCCER_GAMES
from rfqbot.pricing import Leg, MAX_AGE_S, MAX_SPREAD


def _nz(v):
    return None if v is None or (isinstance(v, float) and v != v) else v


class MarketState:
    def __init__(self, markets_df: pd.DataFrame):
        self.pos = {}                 # position id -> (Market, side, clob_yes, fetched_ms, gamma_bid, gamma_ask)
        for r in markets_df.itertuples(index=False):
            score = json.loads(r.score) if isinstance(r.score, str) and r.score != "null" else None
            mk = Market(id=r.market, question=r.question or "", family=r.family, game=r.game, league=r.league,
                        teams=(), team=None if _nz(r.team) is None else int(r.team), is_draw=bool(r.is_draw),
                        over=bool(r.over), player=_nz(r.player), stat=_nz(r.stat), line=_nz(r.line),
                        negrisk=_nz(r.negrisk), score=tuple(score) if score else None,
                        sport_det=r.family in ("moneyline", "totals", "both_teams_to_score", "spreads",
                                               "soccer_team_totals", "soccer_exact_score"),
                        clob_yes=_nz(r.clob_yes), end=_nz(r.end), start=_nz(r.start))
            if r.family.startswith("soccer_") or r.league in ("epl", "ucl", "uel", "lal", "bun", "sea", "fl1", "elc"):
                SOCCER_GAMES.add(r.game)
            self.pos[r.pos] = (mk, int(r.side), _nz(r.clob_yes), int(r.fetched_ms), _nz(r.gamma_bid), _nz(r.gamma_ask))
        self.px = {}                  # clob yes token -> (t_ms, mid, spread)

    def add_gamma(self, m, fetched_ms):
        """Live mode: register a Gamma market record as it is fetched."""
        from rfqbot.legs import parse_market
        k = parse_market(m)
        for i, pos in enumerate(k.positions):
            self.pos[pos] = (k, i, k.clob_yes, int(fetched_ms), _nz(m.get("bestBid")), _nz(m.get("bestAsk")))
        return k

    def apply_snapshot(self, t_ms, tokens, mids, spreads):
        for tok, m, s in zip(tokens, mids, spreads):
            self.px[tok] = (t_ms, m, s)

    def mark_prob(self, pos, now_ms):
        """Last known probability of a leg at or before now (any age, any spread): for marking positions, not for
        quoting. None if we never saw a price."""
        x = self.pos.get(pos)
        if x is None:
            return None
        q = self.px.get(x[2])
        if q is None or q[0] > now_ms:
            return None
        return q[1] if x[1] == 0 else 1 - q[1]

    def leg(self, pos, now_ms):
        """Leg with its point-in-time probability, or a string saying why it cannot be priced."""
        x = self.pos.get(pos)
        if x is None:
            return "unknown leg (no metadata)"
        mk, side, tok, fetched, gb, ga = x
        q = self.px.get(tok)
        if q is not None and q[0] <= now_ms and now_ms - q[0] <= MAX_AGE_S * 1000:
            t, mid, spr = q
        elif fetched <= now_ms and now_ms - fetched <= MAX_AGE_S * 1000 and gb is not None and ga is not None and ga > gb:
            t, mid, spr = fetched, (gb + ga) / 2, ga - gb
        else:
            return "no recent leg price"
        if spr != spr or spr <= 0:
            return "no two-sided book"
        if spr > MAX_SPREAD:
            return "leg spread too wide"
        if not (0 < mid < 1):
            return "leg price at 0 or 1"
        p = mid if side == 0 else 1 - mid
        return Leg(pos=pos, mk=mk, side=side, p=p, spread=spr, age_s=(now_ms - t) / 1000)

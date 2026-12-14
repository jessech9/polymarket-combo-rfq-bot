"""The quoting bot: one decision function used by both the historical replay and the live paper mode.

Lifecycle of one RFQ, as recorded in the quote log:
  RECEIVED -> REJECTED (reason)                                   no quote sent
           -> QUOTED -> EXPIRED      (no trade on this RFQ)
                     -> LOST         (RFQ traded at a better price than ours: another maker won)
                     -> DECLINED     (we were best, but at last look our fair moved through our price: cancel)
                     -> EXECUTED -> SETTLED (won / lost / void) or OPEN at the end of the data
A requester re-sends the same RFQ about once a second while the slip is open; every re-send is re-priced (a draft
quote revision), so one session can have many quotes.
"""
import hashlib, math
from dataclasses import dataclass
import pandas as pd
from rfqbot.pricing import fair_value, quote, Params, MAX_LEGS, MIN_FAIR, MAX_FAIR
from rfqbot.risk import RiskBook, Position, combo_deltas

ACCEPT_WINDOW_MS = 10_000          # requester has 10 s to accept the best quote
SPORT = {"nba": "basketball", "wnba": "basketball", "cbb": "basketball", "euroleague": "basketball",
         "nhl": "hockey", "nfl": "football", "cfb": "football", "mlb": "baseball", "atp": "tennis", "wta": "tennis",
         "cs2": "esports", "lol": "esports", "val": "esports", "dota2": "esports", "ufc": "mma", "cricket": "cricket"}


def sport_of(mk):
    from rfqbot.legs import SOCCER_GAMES
    if mk.game in SOCCER_GAMES or mk.family.startswith("soccer"):
        return "soccer"
    return SPORT.get(mk.league, "other")


_START = {}


def start_ms(mk):
    """Game start time in ms (parsed once per market), or None if unknown."""
    if mk.id not in _START:
        try:
            ts = pd.Timestamp(mk.start) if mk.start else None
            _START[mk.id] = None if ts is None or pd.isna(ts) else int(ts.value // 1_000_000)
        except (ValueError, TypeError):
            _START[mk.id] = None
    return _START[mk.id]


def size_bucket(n):
    return "2" if n <= 2 else "3" if n == 3 else "4-5" if n <= 5 else "6-8" if n <= 8 else "9+"


def stable_frac(s):
    return int(hashlib.blake2b(s.encode(), digest_size=8).hexdigest(), 16) / 2 ** 64


@dataclass(slots=True)
class QuoteRec:
    rfq_id: str
    t_ms: int
    session: str
    revision: int
    direction: str
    n_legs: int
    status: str
    reason: str
    fair: float = math.nan
    indep: float = math.nan
    price: float = math.nan
    shares: float = 0.0
    req_size: float = 0.0
    edge_usd: float = 0.0
    util: float = math.nan
    widen: float = 1.0
    skew: float = 0.0
    sport: str = ""
    same_game: bool = False
    size_bucket: str = ""
    items: str = ""
    sampled: bool = False
    traded_price: float = math.nan


class Bot:
    def __init__(self, state, table, params: Params = None, risk: RiskBook = None):
        self.state = state
        self.table = table
        self.P = params or Params()
        self.risk = risk or RiskBook()
        self.quotes = {}           # rfq_id -> (QuoteRec, legs, fair)

    def legs_for(self, leg_ids, now_ms):
        legs = []
        for p in leg_ids:
            L = self.state.leg(p, now_ms)
            if isinstance(L, str):
                return None, L
            # In-play prices move within seconds; our leg snapshots are up to a minute old, so anyone accepting a
            # quote on a live game likely knows more than we do (the first dry-run hour showed exactly this).
            if not self.P.quote_inplay:
                st = start_ms(L.mk)
                if st is not None and st <= now_ms:
                    return None, "game in play (leg prices too slow)"
            legs.append(L)
        return legs, None

    def on_request(self, r, now_ms, weight=1.0):
        """r: object with rfq_id, legs, direction, size, size_unit, session, revision, deadline_ms."""
        self.risk.expire_pending(now_ms)
        rec = QuoteRec(rfq_id=r.rfq_id, t_ms=now_ms, session=r.session, revision=r.revision, direction=r.direction,
                       n_legs=len(r.legs), status="REJECTED", reason="", req_size=r.size,
                       size_bucket=size_bucket(len(r.legs)))
        if r.side != "YES":
            rec.reason = "only YES combos are quoted"
            return self._done(rec)
        if len(r.legs) > MAX_LEGS:
            rec.reason = f"more than {MAX_LEGS} legs"
            return self._done(rec)
        legs, why = self.legs_for(r.legs, now_ms)
        if legs is None:
            rec.reason = why
            return self._done(rec)
        rec.sport = sports = "|".join(sorted({sport_of(L.mk) for L in legs}))
        if "|" in sports:
            rec.sport = "mixed"
        if hasattr(self.table, "now"):
            self.table.now = now_ms          # challenger tables read live prices: only those known at this time
        f = fair_value(legs, self.table)
        rec.fair, rec.indep, rec.same_game = f.fair, f.indep, f.max_block >= 2
        if f.reject:
            rec.reason = f.reject
            return self._done(rec)
        if not (MIN_FAIR <= f.fair <= MAX_FAIR):
            rec.reason = "fair outside quotable range"
            return self._done(rec)
        short = r.direction == "BUY"                    # requester buys YES -> we sell YES (short)
        ml_ps = (1 - f.fair) if short else f.fair        # per-share max loss (refined after pricing)
        shares_req = r.size / f.fair if r.size_unit == "notional" else r.size
        dps = combo_deltas([(L.pos, L.mk.id, L.side, L.p, L.mk.game) for L in legs], f.fair, 1.0,
                           "short" if short else "long")
        games = tuple(sorted({L.mk.game for L in legs}))
        a = self.risk.assess(games, dps, ml_ps, r.condition_id, shares_req, f.fair, None)
        if a["action"] == "reject":
            rec.reason = a["reason"]
            return self._done(rec)
        price, items = quote(f, legs, r.direction, a["shares"] * ml_ps, self.P, a["widen"], a["skew"])
        if short and price <= f.fair or (not short) and price >= f.fair:
            rec.reason = "no edge after adjustments"
            return self._done(rec)
        shares = min(a["shares"], (r.size / price) if r.size_unit == "notional" else r.size)
        ml = shares * ((1 - price) if short else price)
        rec.status, rec.reason = "QUOTED", a["reason"]
        rec.price, rec.shares, rec.util, rec.widen, rec.skew = price, shares, a["util"], a["widen"], a["skew"]
        rec.edge_usd = shares * ((price - f.fair) if short else (f.fair - price))
        rec.items = "; ".join(f"{n} {v:+.4f}" for n, v, _ in items)
        self.risk.on_quote(r.rfq_id, r.deadline_ms + ACCEPT_WINDOW_MS, ml, games, weight)
        self.quotes[r.rfq_id] = (rec, legs, f, r.condition_id, games)
        return rec

    def _done(self, rec):
        self.quotes[rec.rfq_id] = (rec, None, None, None, None)
        return rec

    def on_trade(self, t, now_ms):
        """t: executed RFQ (rfq_id, price, shares, direction). Returns the new Position or None."""
        x = self.quotes.get(t.rfq_id)
        if x is None:
            return None
        rec, legs, f, cond, games = x
        rec.traded_price = t.price
        if rec.status != "QUOTED":
            return None
        short = rec.direction == "BUY"
        best = rec.price <= t.price + 1e-9 if short else rec.price >= t.price - 1e-9
        if rec.rfq_id in self.risk.pending:
            self.risk._drop_pending(rec.rfq_id)              # the RFQ is done either way
        if not best:
            rec.status = "LOST"
            return None
        # last look: re-price with the data we would have had when the requester accepted (the trade broadcast
        # arrives 8-16 s later, so use the execution time when it is known)
        t_lk = min(now_ms, int(getattr(t, "executed_ms", now_ms) or now_ms))
        legs2, why = self.legs_for([L.pos for L in legs], t_lk)
        if hasattr(self.table, "now"):
            self.table.now = t_lk
        f2 = fair_value(legs2, self.table).fair if legs2 else f.fair
        if (short and rec.price < f2) or ((not short) and rec.price > f2):
            rec.status, rec.reason = "DECLINED", f"last look: fair moved {f.fair:.4f} -> {f2:.4f} through our price"
            return None
        # size of the actual execution: requester BUY spends shares x price in notional, which at our (better or
        # equal) price buys notional / our price shares; requester SELL sells t.shares
        shares = min(rec.shares, t.shares * t.price / rec.price) if short else min(rec.shares, t.shares)
        direction = "short" if short else "long"
        leg_rows = [(L.pos, L.mk.id, L.side, L.p, L.mk.game) for L in legs]
        pos = Position(rfq_id=rec.rfq_id, condition_id=cond, t_ms=now_ms, direction=direction, shares=shares,
                       price=rec.price, fair=f.fair, legs=leg_rows, n_legs=len(legs),
                       max_loss=shares * ((1 - rec.price) if short else rec.price), games=games,
                       deltas=combo_deltas(leg_rows, f.fair, shares, direction),
                       tag={"sport": rec.sport, "same_game": rec.same_game, "size_bucket": rec.size_bucket,
                            "edge_usd": shares * ((rec.price - f.fair) if short else (f.fair - rec.price)),
                            "indep": f.indep})
        self.risk.on_fill(pos)
        rec.status = "EXECUTED"
        return pos

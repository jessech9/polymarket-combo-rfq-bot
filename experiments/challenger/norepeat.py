"""POST-HOC CHALLENGER (not the frozen bot): refuse a combo we have already filled.

Finding (dev window, Dec 8 20:00 - Dec 9 22:00 UTC): combos the bot filled more than once hit far more often than
the model said (19 combos: model ~18%, actual ~42%; P&L -$837 vs +$101 expected edge), while combos filled once
were fine (+$840 vs +$506). Repeat requests for the same parlay look like informed / herding flow.
Rule (no tunable parameter): once we hold or have held a fill on a condition_id, reject further requests for it.
Live-implementable: it uses only the bot's own fill history.

Usage: python3 -m experiments.challenger.norepeat --start 20261208-20 --end 20261209-22 --tag norep_dev
"""
import argparse, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from rfqbot import bot as B, backtest as BT

_orig_req, _orig_trade = B.Bot.on_request, B.Bot.on_trade


def on_request(self, r, now_ms, weight=1.0):
    seen = self.__dict__.setdefault("_filled_combos", set())
    if r.condition_id in seen:
        rec = B.QuoteRec(rfq_id=r.rfq_id, t_ms=now_ms, session=r.session, revision=r.revision,
                         direction=r.direction, n_legs=len(r.legs), status="REJECTED",
                         reason="challenger: combo already filled", req_size=r.size,
                         size_bucket=B.size_bucket(len(r.legs)))
        return self._done(rec)
    return _orig_req(self, r, now_ms, weight)


def on_trade(self, t, now_ms):
    pos = _orig_trade(self, t, now_ms)
    if pos is not None:
        self.__dict__.setdefault("_filled_combos", set()).add(pos.condition_id)
    return pos


B.Bot.on_request, B.Bot.on_trade = on_request, on_trade

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=float, default=0.005)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--start"); ap.add_argument("--end")
    a = ap.parse_args()
    BT.run(a.sample, 1.0, a.tag, start=a.start, end=a.end)

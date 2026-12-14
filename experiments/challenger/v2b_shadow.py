"""SHADOW CANDIDATE v2b (pre-registered, NOT the frozen v2): v1 + no-repeat + no sales of combos with fair in [8%, 25%).

Rule 1 (no repeat, experiments/challenger/norepeat.py): once we have filled a combo, refuse further requests for it.
Rule 2 (no mid-longshot sales): refuse to SELL a combo whose fair is in [8%, 25%).
    Evidence (experiments/challenger/README in FREEZE_V2.md): every pre-game parlay trade Dec 8 20:00 - Dec 11 21:00
    UTC (~18k, settled), restricted to the trades a quote at fair x (1 + margin) would have won. In the 8-25% band the
    winning seller lost money in every sub-band, in both the dev and the test window, at 3% and at 6% margin
    (6%: about -9% to -14% of max loss per trade, combo-clustered t -1.1 to -2.5); raising the margin made it worse
    (the trades a higher price still wins are the more informed ones). Below 8% and from 25% up it was flat to positive.
    The band edges come from that table (dev + test pooled), so the rule is fitted on past data; its only honest test
    is data after the freeze.
Everything else is v1 unchanged (rfqbot/*.py are not edited; these rules are patched on top).

Usage: python3 experiments/challenger/v2b_shadow.py --start YYYYMMDD-HH --end YYYYMMDD-HH --tag v2_xxx
"""
import argparse, sys, pathlib, importlib.util
HERE = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))
from rfqbot import bot as B, backtest as BT, pricing as PR

NO_SELL_LO, NO_SELL_HI = 0.08, 0.25

_spec = importlib.util.spec_from_file_location("norepeat", HERE.with_name("norepeat.py"))
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))        # rule 1

_orig_fair_value = B.fair_value
_ctx = {"short": False}


def fair_value(legs, table):
    f = _orig_fair_value(legs, table)
    if _ctx["short"] and not f.reject and NO_SELL_LO <= f.fair < NO_SELL_HI:
        f.reject = f"v2: no sales of combos with fair in [{NO_SELL_LO:.0%}, {NO_SELL_HI:.0%})"   # rule 2
    return f


_inner_req = B.Bot.on_request


def on_request(self, r, now_ms, weight=1.0):
    _ctx["short"] = (r.direction == "BUY")          # requester buys YES -> we would sell
    try:
        return _inner_req(self, r, now_ms, weight)
    finally:
        _ctx["short"] = False                        # last look in on_trade re-prices with the rule off


B.fair_value = fair_value
B.Bot.on_request = on_request

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=float, default=0.005)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--start"); ap.add_argument("--end")
    a = ap.parse_args()
    BT.run(a.sample, 1.0, a.tag, start=a.start, end=a.end)

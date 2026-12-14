"""SHADOW CANDIDATE v2i (pre-registered, NOT the frozen v2): v2 (no-repeat) + also quote games already in play.

Rule 1 (no repeat, experiments/challenger/norepeat.py): once we have filled a combo, refuse further requests for it.
Rule 2 (in-play on): the v1 rule "do not quote legs whose game has started" is switched off, using the replay's
    existing option Params(quote_inplay=True) -- the same switch as v1's pre-registered 'inplay' variant.
    Why test it: v1 excluded in-play after one bad dev hour (80 of 83 fills on live Champions League games, +$164 edge
    at fill, -$424 an hour later; leg prices are snapshots up to a minute old). On v1's test window the in-play variant's
    extra live fills made +$6,048 vs +$3,801 expected, but without its 10 largest wins it was -$1,040. Two windows
    disagree, each driven by a few tickets, so the question is open. Registered after seeing that test-window result.
Everything else is v1 unchanged (rfqbot/*.py are not edited). Leg prices are still the recorded snapshots, so this
tests "does in-play pay even with slow prices", not in-play with a fast feed.

Usage: python3 experiments/challenger/v2i_shadow.py --start YYYYMMDD-HH --end YYYYMMDD-HH --tag v2i_test
"""
import argparse, sys, pathlib, importlib.util
HERE = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))
from rfqbot import backtest as BT
from rfqbot.pricing import Params

_spec = importlib.util.spec_from_file_location("norepeat", HERE.with_name("norepeat.py"))
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))        # rule 1

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=float, default=0.005)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--start"); ap.add_argument("--end")
    a = ap.parse_args()
    BT.run(a.sample, 1.0, a.tag, params=Params(quote_inplay=True), start=a.start, end=a.end)    # rule 2

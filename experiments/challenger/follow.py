"""REJECTED CANDIDATE (not in v2): never undercut the last traded price. Dev +$107 vs +$503 for no-repeat; test no better than v1.

Finding (market-wide markouts, Dec 8-11): the frozen pricer is calibrated on average (model 20.3% vs actual 18.6%
over all pre-game parlay trades), but the combos the bot WINS are the ones where every other maker priced well
above our fair (median +12% to +26%), and there the others were right (bot-filled-2+ combos: model 24%, hit 59%).
That is the winner's curse: being the cheapest quote is evidence our fair is too low.

Rule (no tunable parameter, live-implementable from the public RFQ_TRADE feed): remember the last executed price
of each combo and direction. When quoting the same combo again, sell no cheaper than that price (buy no dearer).
--norepeat also applies the no-repeat rule from norepeat.py.

Usage: python3 experiments/challenger/follow.py --start 20261208-20 --end 20261209-22 --tag follow_dev
"""
import argparse, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from rfqbot import bot as B, backtest as BT

_orig_req, _orig_trade = B.Bot.on_request, B.Bot.on_trade


def on_trade(self, t, now_ms):
    pos = _orig_trade(self, t, now_ms)            # our fill decision uses the quote made BEFORE this trade
    self.__dict__.setdefault("_last_px", {})[(t.condition_id, t.direction)] = float(t.price)
    return pos


def on_request(self, r, now_ms, weight=1.0):
    rec = _orig_req(self, r, now_ms, weight)
    last = self.__dict__.get("_last_px", {}).get((r.condition_id, r.direction))
    if rec.status != "QUOTED" or last is None:
        return rec
    short = r.direction == "BUY"
    new = max(rec.price, last) if short else min(rec.price, last)
    if new != rec.price:
        if r.size_unit == "notional":
            rec.shares = min(rec.shares, r.size / new)
        rec.price = new
        rec.edge_usd = rec.shares * ((new - rec.fair) if short else (rec.fair - new))
        rec.items += f"; follow last trade {last:.4f}"
    return rec


B.Bot.on_request, B.Bot.on_trade = on_request, on_trade

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=float, default=0.005)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--norepeat", action="store_true")
    ap.add_argument("--start"); ap.add_argument("--end")
    a = ap.parse_args()
    if a.norepeat:
        import importlib.util
        spec = importlib.util.spec_from_file_location("norepeat", pathlib.Path(__file__).with_name("norepeat.py"))
        spec.loader.exec_module(importlib.util.module_from_spec(spec))   # patches on top of the follow rule
    BT.run(a.sample, 1.0, a.tag, start=a.start, end=a.end)

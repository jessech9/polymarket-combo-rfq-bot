"""REJECTED CANDIDATE (not in v2): v1 + no-repeat + longshot size cap. Failed its dev check (2026-12-12): dev settled P&L -$408 vs +$503 for no-repeat alone, so it was dropped before the v2 freeze.

Rule 1 (no repeat): once we have filled a combo, refuse further requests for it.
    Why: v1 won the same parlay again and again exactly when its fair was below every other maker's, and those
    parlays hit far more than modelled (bot-filled-2+ combos: model 24%, actual 59%; market-wide repeats are fine).
Rule 2 (longshot size cap): when we SELL a combo, the per-combo max-loss limit scales with the combo's fair:
        cap = combo_frac x equity x min(1, fair / 0.25)      ($500 at fair >= 25%, $200 at 10%, $100 at 5%)
    Why: we win the parlays the rest of the market prices above us, so our fair is biased low exactly on the tickets
    we hold; on a longshot that bias costs most (we risk ~(1-p)/p times the premium). Scaling the cap with fair keeps
    the ratio of max loss to premium collected at or below about 3x the level of a 25% parlay. 0.25 is a round
    number chosen by that argument, not fitted.
Everything else is v1 unchanged (rfqbot/*.py are not edited; these rules are patched on top).

Usage: python3 experiments/challenger/longshot_cap_rejected.py --start YYYYMMDD-HH --end YYYYMMDD-HH --tag v2_xxx
"""
import argparse, sys, pathlib, importlib.util
HERE = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))
from rfqbot import risk as R, backtest as BT

LONGSHOT_REF = 0.25

_spec = importlib.util.spec_from_file_location("norepeat", HERE.with_name("norepeat.py"))
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))        # rule 1

_orig_assess = R.RiskBook.assess


def assess(self, games, deltas_per_share, ml_per_share, condition_id, shares_req, fair, legs_markets):
    short = abs(ml_per_share - (1 - fair)) < 1e-12                       # bot.py passes 1-fair when we sell YES
    if not short or fair >= LONGSHOT_REF:
        return _orig_assess(self, games, deltas_per_share, ml_per_share, condition_id, shares_req, fair, legs_markets)
    base = self.L.combo_frac
    self.L.combo_frac = base * fair / LONGSHOT_REF                      # rule 2
    try:
        return _orig_assess(self, games, deltas_per_share, ml_per_share, condition_id, shares_req, fair, legs_markets)
    finally:
        self.L.combo_frac = base


R.RiskBook.assess = assess

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=float, default=0.005)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--start"); ap.add_argument("--end")
    a = ap.parse_args()
    BT.run(a.sample, 1.0, a.tag, start=a.start, end=a.end)

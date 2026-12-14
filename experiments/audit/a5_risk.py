"""Synthetic checks of RiskBook behaviour (no data)."""
from rfqbot.risk import RiskBook, Position, combo_deltas

# 1) 'reduces' compares a PER-SHARE delta with the book's TOTAL delta, then drops every cap except collateral
rb = RiskBook()
legs = [("p", "m1", 0, 0.5, "g1")]
pos = Position(rfq_id="r1", condition_id="c1", t_ms=0, direction="short", shares=200, price=0.55, fair=0.5,
               legs=legs, n_legs=1, max_loss=90, games=("g1",), deltas=combo_deltas(legs, 0.5, 200, "short"))
rb.on_fill(pos)
print("book delta on m1:", rb.market_delta)                       # -200
dps = combo_deltas(legs, 0.5, 1.0, "long")                          # +1 per share
a = rb.assess(("g1",), dps, 0.5, "c2", 50_000, 0.5, None)          # requester SELLs 50,000 shares
print("assess:", {k: a[k] for k in ("action", "shares", "reduces", "reason")})
post = rb.market_delta["m1"] + a["shares"] * dps["m1"]
print(f"post-trade delta on m1: {post:,.0f} vs limit {0.03 * rb.equity():,.0f}; "
      f"game max loss {a['shares'] * 0.5:,.0f} vs limit {0.04 * rb.equity():,.0f}; combo limit {0.01 * rb.equity():,.0f}")

# 2) settle() leaves the stale mark of the settled position inside mtm -> equity double counts it
rb = RiskBook()
p = Position(rfq_id="r", condition_id="c", t_ms=0, direction="short", shares=100, price=0.25, fair=0.2,
             legs=[], n_legs=1, max_loss=75, games=("g",), deltas={})
rb.on_fill(p)
rb.mark({"r": 0.95})                                                # late in the game the combo is almost won
print("equity before settle:", rb.equity())                         # 50000 - 70
rb.settle("r", True)
print("equity right after settle:", rb.equity(), "(true: 49925)")   # 50000 - 75 - 70

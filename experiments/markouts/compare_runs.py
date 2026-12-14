"""Compare replay runs on fills, edge at fill, and P&L 30 minutes after fill (fair re-priced by markouts.py).

    python3 experiments/markouts/compare_runs.py dev2 dev3
"""
import sys, pathlib
import numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[2]
M = pd.read_parquet(ROOT / "experiments" / "markouts" / "markouts.parquet")[["rfq_id", "fair_30m", "payoff", "all_resolved"]]
for tag in sys.argv[1:]:
    F = pd.read_parquet(ROOT / "out" / f"fills_{tag}.parquet").merge(M, on="rfq_id", how="left")
    s = np.where(F.direction == "short", 1, -1)
    e0 = (s * (F.price - F.fair) * F.shares).sum()
    m = F.fair_30m.notna()
    e30 = (s * (F.price - F.fair_30m) * F.shares)[m].sum()
    e0m = (s * (F.price - F.fair) * F.shares)[m].sum()
    r = F.all_resolved.fillna(False) & F.payoff.notna()
    es = (s * (F.price - F.payoff) * F.shares)[r].sum()
    print(f"{tag}: fills {len(F)}, premium ${(F.price * F.shares).sum():,.0f}, edge at fill ${e0:+.0f}; "
          f"with 30m re-price ({m.sum()}): edge ${e0m:+.0f} -> 30m P&L ${e30:+.0f}; settled all-legs ({r.sum()}): ${es:+.0f}")

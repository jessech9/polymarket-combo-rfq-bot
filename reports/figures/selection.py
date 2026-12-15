"""Figure for the write-up: v1's priced vs actual hit rate on sold parlays, by what happened to the quote.
Numbers are the output of experiments/challenger/quoted_vs_hit.py (requester BUY rows, per quote):
    python3 experiments/challenger/quoted_vs_hit.py rho1 20261210-00 20261212-04
    python3 experiments/challenger/quoted_vs_hit.py v1_ctrl 20261212-04 20261214-06
"""
import pathlib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

groups = ["everything\nwe quoted", "traded,\nanother maker won", "traded,\nwe won (fills)"]
data = {  # window: (our fair, actual) per group
    "v1 test window (Dec 10-12)": [(33.3, 31.7), (24.0, 21.2), (17.1, 28.5)],
    "new window (Dec 12-14)": [(32.0, 27.9), (25.0, 25.2), (18.7, 22.7)],
}
plt.rcParams.update({"font.family": "serif", "font.size": 9})
fig, axes = plt.subplots(1, 2, figsize=(6.5, 2.6), sharey=True)
x = np.arange(len(groups)); w = 0.36
for ax, (title, vals) in zip(axes, data.items()):
    fair = [v[0] for v in vals]; act = [v[1] for v in vals]
    b1 = ax.bar(x - w / 2, fair, w, color="#9fb7d9", label="our fair (priced)")
    b2 = ax.bar(x + w / 2, act, w, color="#1f4e8c", label="actual hit rate")
    for b in list(b1) + list(b2):
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.6, f"{b.get_height():.0f}%", ha="center", fontsize=7.5)
    ax.set_xticks(x, groups, fontsize=7.5); ax.set_title(title, fontsize=9)
    ax.spines[["top", "right"]].set_visible(False); ax.set_ylim(0, 40)
axes[0].set_ylabel("hit rate of sold parlays (%)")
axes[0].legend(frameon=False, fontsize=7.5, loc="upper right")
fig.tight_layout()
fig.savefig(pathlib.Path(__file__).with_name("selection.pdf"))

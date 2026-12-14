"""Housekeeping loop while collecting: normalize completed hours, then refresh settlements.

    python3 -m rfqbot.maintain --every 20
"""
import argparse, subprocess, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("--every", type=float, default=20, help="minutes between runs")
a = ap.parse_args()
while True:
    for mod in ("rfqbot.store", "rfqbot.settle"):
        t0 = time.time()
        r = subprocess.run([sys.executable, "-m", mod], capture_output=True, text=True)
        print(time.strftime("%Y-%m-%d %H:%M:%S"), mod, f"exit {r.returncode} ({time.time() - t0:.0f}s)",
              (r.stdout.strip().splitlines() or [""])[-1][:200], r.stderr.strip()[-300:] if r.returncode else "",
              flush=True)
    time.sleep(60 * a.every)

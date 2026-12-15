#!/usr/bin/env bash
# Rebuild everything from the raw recordings: normalize, settle, fit correlations, replay (base + sensitivity), report.
#   ./run_all.sh            # full pipeline
#   REFIT=1 ./run_all.sh    # refit the correlation table (it is frozen by default)
set -euo pipefail
cd "$(dirname "$0")"
python3 -m rfqbot.store
python3 -m rfqbot.settle
# the correlation table is frozen (data/corr_table.json, fitted on data/hist/pregame_frozen.csv); refit only on request
if [ -n "${REFIT:-}" ] || [ ! -f data/corr_table.json ]; then python3 -m rfqbot.fitcorr; fi
SAMPLE="${SAMPLE:-0.005}"
# frozen test window (see WRITEUP.pdf section 5); override with START=... END=... for the development window
START="${START:-20261210-00}"
END="${END:-20261213-00}"
W="--start $START --end $END"
for s in 1 0 0.5 1.5; do   # sequential: each run holds the replay in memory
  python3 -m rfqbot.backtest --rho-scale "$s" --sample "$SAMPLE" $W --tag "rho$s" > "logs/backtest_rho$s.log" 2>&1
done
python3 -m rfqbot.backtest --rho-scale 1 --sample "$SAMPLE" $W --tag norisk --no-risk > logs/backtest_norisk.log 2>&1
python3 -m rfqbot.backtest --rho-scale 1 --sample "$SAMPLE" $W --tag inplay --inplay > logs/backtest_inplay.log 2>&1
python3 -m rfqbot.report --base rho1 --sens rho0,rho0.5,rho1,rho1.5 --norisk norisk --inplay inplay > /dev/null
python3 -m pytest -q tests
echo "done: reports/REPORT_RESULTS.md"

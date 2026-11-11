#!/bin/bash
set -euo pipefail

PROJECT=/projects/rhoehn/CSCI-6330/full-test
# For a small submission check, use STOPS="5 6" and SEED_END=2.

#STOPS="5 6 7 8"
STOPS="5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20"

SEED_START=0
SEED_END=100

BATCH_NAME="four-searches-$(date -u +%Y%m%dT%H%M%SZ)-$$"
RESULTS_DIR="$PROJECT/results/$BATCH_NAME"
mkdir -p "$PROJECT/logs" "$RESULTS_DIR"
echo "Results directory: $RESULTS_DIR"

JOB_COUNT=0
for N_STOPS in $STOPS; do
    for ((SEED=SEED_START; SEED<=SEED_END; SEED++)); do
        sbatch \
            --job-name="best-stops-${N_STOPS}-seed-${SEED}" \
            "$PROJECT/Runner-Best.slurm" "$N_STOPS" "$SEED" "$RESULTS_DIR"
        JOB_COUNT=$((JOB_COUNT + 1))
    done
done

echo "Submitted ${JOB_COUNT} Best jobs."
echo "Each job runs all four methods five times: 20 solver executions per job."
echo "Results directory: $RESULTS_DIR"
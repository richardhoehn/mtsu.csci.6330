#!/bin/bash


BATCH="results/four-searches-20261110T175039Z-1945347/"
MERGED="$BATCH/Full-Results-5-20.csv"

python collect_results.py "$BATCH/best-stops-*-seed-*-job-*.csv" \
  --output "$MERGED"

python audit_full_coverage.py "$MERGED"

python summarize_logs.py "$MERGED" --output-prefix "$BATCH/summary"

MERGED="$BATCH/Analysis-Results.csv"

python collect_results.py \
    "$BATCH/best-stops-*-seed-[0-9]-job-*.csv" \
    "$BATCH/best-stops-*-seed-[0-9][0-9]-job-*.csv" \
    --output "$MERGED"

python summarize_logs.py "$MERGED" --output-prefix "$BATCH/analysis"
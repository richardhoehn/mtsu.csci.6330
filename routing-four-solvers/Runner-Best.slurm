#!/bin/bash
#SBATCH --job-name=runner-best-four
#SBATCH --account=mtsu
#SBATCH --partition=research
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --time=48:00:00
#SBATCH --output=/projects/rhoehn/CSCI-6330/full-test/logs/%x_%j.out
#SBATCH --error=/projects/rhoehn/CSCI-6330/full-test/logs/%x_%j.err

set -euo pipefail
PROJECT=/projects/rhoehn/CSCI-6330/full-test
N_STOPS="${1:?Pass the stop count}"
SEED="${2:?Pass the scenario seed}"
RESULTS_DIR="${3:-$PROJECT/results}"

source /opt/ohpc/pub/apps/anaconda/etc/profile.d/conda.sh
conda activate /projects/rhoehn/envs/rl

cd "$PROJECT"
mkdir -p "$RESULTS_DIR"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1

python -u Runner-Best.py \
    --stops "$N_STOPS" \
    --seed-start "$SEED" \
    --seeds 1 \
    --repeats 5 \
    --workers "${SLURM_CPUS_PER_TASK:-16}" \
    --split-depth 2 \
    --start-method spawn \
    --output "$RESULTS_DIR/best-stops-${N_STOPS}-seed-${SEED}-job-${SLURM_JOB_ID}.csv"

"""Summarize Spark event logs and render the five experiment plots."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt

from experiments import read_stage_tasks

CORES = (1, 2, 4, 8)
SERIAL = 0.12
BLUE = "#14648b"
TEAL = "#12766d"
ORANGE = "#af5426"


def read_task_counts(log_dir, groups):
    stage_groups = defaultdict(set)
    tasks = defaultdict(int)
    for path in log_dir.glob("local-*"):
        with path.open() as stream:
            for line in stream:
                event = json.loads(line)
                if event["Event"] == "SparkListenerJobStart":
                    group = (event.get("Properties") or {}).get("spark.jobGroup.id")
                    if group in groups:
                        for stage in event["Stage IDs"]:
                            stage_groups[path, stage].add(group)
                elif event["Event"] == "SparkListenerTaskEnd" and event["Task End Reason"]["Reason"] == "Success":
                    tasks[path, event["Stage ID"]] += 1
    return {group: sum(count for stage, count in tasks.items() if group in stage_groups[stage]) for group in groups}


def load_results(directory):
    rows = []
    for path in sorted(directory.glob("batch-*.json")):
        batch = json.loads(path.read_text())
        e4 = {row["group"]: row["sales_count"] for row in batch if row["experiment"] == "E4"}
        e3 = {row["group"] for row in batch if row["experiment"] == "E3"}
        if e3:
            task_counts = read_task_counts(path.with_suffix(".events"), e3)
            for row in batch:
                if row["experiment"] == "E3":
                    row["successful_tasks"] = task_counts[row["group"]]
        if e4:
            detail = read_stage_tasks(path.with_suffix(".events"), e4)
            for row in batch:
                if row["experiment"] == "E4":
                    row.update(detail[row["group"]])
        rows.extend(batch)
    for p in sorted(directory.glob("stream*.json")):
        rows.extend(json.loads(p.read_text()))
    return rows


def summarize(rows):
    def selected(experiment):
        return [row for row in rows if row["experiment"] == experiment]

    strong, weak = [], []
    for cores in CORES:
        for result, experiment in [(strong, "E1"), (weak, "E2")]:
            trials = [row for row in selected(experiment) if row["cores"] == cores]
            assert trials and len({row["sales_count"] for row in trials}) == 1
            result.append(dict(cores=cores, seconds=median(row["seconds"] for row in trials),
                               sales=trials[0]["sales_count"]))
    for result, parallel in zip(strong, weak):
        n = result["cores"]
        speedup = strong[0]["seconds"] / result["seconds"]
        result.update(
            speedup=speedup, efficiency=speedup/n,
            karp_flatt=(1/speedup-1/n)/(1-1/n) if n > 1 else None,
            amdahl=1/(SERIAL+(1-SERIAL)/n), gustafson=n-SERIAL*(n-1),
        )
        parallel.update(seconds_per_core=parallel["seconds"]/n,
                        weak_efficiency=weak[0]["seconds"]/parallel["seconds"])

    shuffle = []
    for partitions in sorted({row["partitions"] for row in selected("E3")}):
        trials = [row for row in selected("E3") if row["partitions"] == partitions]
        shuffle.append(dict(partitions=partitions, seconds=median(row["seconds"] for row in trials),
                            tasks=round(median(row["successful_tasks"] for row in trials))))

    skew = selected("E4")
    stream = []
    for rate in sorted({row["offered_rows_per_second"] for row in selected("E5")}):
        trials = [row for row in selected("E5") if row["offered_rows_per_second"] == rate]
        trigger = trials[0]["trigger_seconds"]
        longest = max(row["seconds"] for row in trials)
        stream.append(dict(rate=rate, max_seconds=longest,
                           median_seconds=median(row["seconds"] for row in trials),
                           kept_up=longest <= trigger, trigger_seconds=trigger))
    return dict(E1=strong,E2=weak,E3=shuffle,E4=skew,E5=stream)


def charts(data, out):
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False})
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.2), layout="constrained")
    ax[0].plot(CORES, CORES, "--", color="#677789", label="Ideal")
    ax[0].plot(CORES, [r["amdahl"] for r in data["E1"]], ":", lw=2,
               color=ORANGE, label="Amdahl (s = 0.12)")
    ax[0].plot(CORES, [r["speedup"] for r in data["E1"]], "o-", color=BLUE, label="Measured")
    ax[0].set(title="E1 · Strong scaling", xlabel="Spark local task slots", ylabel="Speedup vs. local[1]", xticks=CORES)
    ax[0].legend(frameon=False)
    ax[1].plot(CORES, [r["seconds"] for r in data["E2"]], "o-", color=TEAL, label="Batch elapsed")
    ax[1].plot(CORES, [r["seconds_per_core"] for r in data["E2"]], "s--", color=BLUE, label="Elapsed / slots")
    ax[1].set(title="E2 · Weak scaling", xlabel="Slots (1.25M unique sales per slot)", ylabel="Seconds", xticks=CORES)
    ax[1].legend(frameon=False)
    for axis in ax: axis.grid(axis="y", alpha=.25)
    fig.savefig(out/"scaling.png", dpi=180)
    plt.close(fig)

    fig, ax = plt.subplots(1, 3, figsize=(14, 4.1), layout="constrained")
    e3, e4, e5 = (data[k] for k in ("E3","E4","E5"))
    ax[0].plot([r["partitions"] for r in e3], [r["seconds"] for r in e3], "o-", color=BLUE)
    ax[0].set(xscale="log", title="E3 · Shuffle partitions", xlabel="Configured partitions (log scale)", ylabel="Elapsed seconds")
    positions = range(len(e4))
    ax[1].bar([i-.17 for i in positions], [r["median_task_ms"] for r in e4], .34, color=TEAL, label="Median")
    ax[1].bar([i+.17 for i in positions], [r["max_task_ms"] for r in e4], .34, color=ORANGE, label="Maximum")
    ax[1].set(title="E4 · Store repartition", ylabel="Task elapsed (ms)",
              xticks=list(positions), xticklabels=[r["variant"].title() for r in e4],
              ylim=(0, 1.28 * max(r["max_task_ms"] for r in e4)))
    ax[1].legend(frameon=False, loc="upper center", ncol=2)
    ax[2].plot([r["rate"] for r in e5], [r["median_seconds"] for r in e5], "o-", color=BLUE, label="Median")
    ax[2].plot([r["rate"] for r in e5], [r["max_seconds"] for r in e5], "s--", color=ORANGE, label="Maximum")
    ax[2].axhline(e5[0]["trigger_seconds"], ls=":", color="#677789", label="Trigger interval")
    ax[2].set(xscale="log", title="E5 · Streaming load", xlabel="Offered events/s (log scale)", ylabel="Trigger execution (s)")
    ax[2].legend(frameon=False)
    for axis in ax: axis.grid(axis="y", alpha=.25)
    fig.savefig(out/"processing.png", dpi=180)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("benchmark_dir", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows = load_results(args.benchmark_dir)
    summary = summarize(rows)
    for name, value in [("measurements.json", rows), ("summary.json", summary)]:
        (args.output_dir / name).write_text(json.dumps(value, indent=2) + "\n")
    charts(summary, args.output_dir)


if __name__ == "__main__":
    main()

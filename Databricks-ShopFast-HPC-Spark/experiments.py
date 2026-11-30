"""Run the five ShopFast experiments in Spark local mode."""
import argparse
import json
import statistics
import time
from pathlib import Path

from pyspark.sql import SparkSession, functions as F

from shopfast import bronze_input, gold_sales, sales_events, silver_sales, store_dimension


def checksum(gold):
    return gold.agg(
        F.sum("sales_count").alias("sales_count"),
        F.sum("sales_cents").alias("sales_cents"),
        F.count("*").alias("gold_rows"),
    ).first().asDict()


def run_batch(spark, data, cores, repeats):
    sc = spark.sparkContext
    stores = store_dimension(spark)
    weak_input = bronze_input(spark, data, cores)
    strong_input = bronze_input(spark, data)

    def measure(label, bronze, partitions, trial, skew_mode="standard"):
        spark.conf.set("spark.sql.shuffle.partitions", str(partitions))
        group = f"{label}-{skew_mode}-{partitions}-{trial}"
        sc.setJobGroup(group, group)
        start = time.perf_counter()
        silver = silver_sales(bronze, stores)
        if skew_mode == "unsalted":
            silver = silver.repartition(partitions, "store_id")
        elif skew_mode == "salted":
            salt = F.when(F.col("store_id") == 0, F.pmod(F.xxhash64("sale_id"), F.lit(16))).otherwise(0)
            silver = silver.withColumn("salt", salt).repartition(partitions, "store_id", "salt")
        verification = checksum(gold_sales(silver))
        sc.clearJobGroup() if hasattr(sc, "clearJobGroup") else sc.setLocalProperty("spark.jobGroup.id", None)
        return dict(experiment=label, cores=cores, partitions=partitions, trial=trial,
                    variant=skew_mode, group=group, seconds=round(time.perf_counter()-start, 4),
                    **verification)

    # Warm up expression evaluation and code generation on excluded input.
    checksum(gold_sales(silver_sales(weak_input.limit(150_000), stores)))
    results = []
    for trial in range(1, repeats + 1):
        strong = measure("E1", strong_input, 64, trial)
        results.append(strong)
        if cores == 8:
            results.append(dict(strong, experiment="E2", reused_e1=True))
        else:
            results.append(measure("E2", weak_input, 64, trial))
    if cores == 8:
        for partitions in (16, 200, 2000):
            results.append(measure("E3", strong_input, partitions, 1))
        results.extend(dict(row, experiment="E3", reused_e1=True)
                       for row in results[:] if row["experiment"] == "E1")
        for variant in ("unsalted", "salted"):
            results.append(measure("E4", strong_input, 64, 1, variant))
    return results


def run_streaming(spark, directory, rate, measured_batches):
    """Drive each trigger with a fixed offered load and persist per-trigger Gold fragments."""
    trigger_seconds = 2
    spark.conf.set("spark.sql.shuffle.partitions", "8")
    stores = store_dimension(spark)
    path = directory / "stream" / str(rate)
    stream = (
        spark.readStream.format("rate-micro-batch")
        .option("rowsPerBatch", rate * trigger_seconds)
        .option("numPartitions", 8)
        .load()
    )

    def process(batch, batch_id):
        events = sales_events(batch.select(F.col("value").alias("id")), duplicates=False)
        gold_sales(silver_sales(events, stores)).write.mode("overwrite").parquet(
            str(path / "gold" / f"batch-{batch_id}")
        )

    query = (
        stream.writeStream.foreachBatch(process)
        .option("checkpointLocation", str(path / "checkpoint"))
        .trigger(processingTime=f"{trigger_seconds} seconds").start()
    )
    try:
        deadline = time.monotonic() + 100
        completed = []
        while time.monotonic() < deadline:
            completed = sorted(
                (p for p in query.recentProgress if p["numInputRows"] > 0),
                key=lambda p: p["batchId"],
            )
            if len(completed) >= measured_batches + 1:
                break
            if not query.isActive:
                raise RuntimeError(f"Streaming query stopped: {query.exception()}")
            time.sleep(0.2)
        if len(completed) < measured_batches + 1:
            raise TimeoutError(f"Only {len(completed)} triggers finished at {rate} rows/s.")
        results = []
        for progress in completed[1:measured_batches+1]:  # Discard the first nonempty batch.
            seconds = progress["durationMs"]["triggerExecution"] / 1000
            results.append(dict(experiment="E5", offered_rows_per_second=rate,
                                trigger_seconds=trigger_seconds, batch_id=progress["batchId"],
                                seconds=seconds, rows=progress["numInputRows"],
                                observed_rows_per_second=round(progress["numInputRows"] / seconds, 2)))
        return results
    finally:
        query.stop()


def read_stage_tasks(log_dir, groups):
    """Use completed Spark event logs to identify the dominant reduce stage for E4."""
    stage_groups, stages = {}, {}
    for path in log_dir.iterdir():
        if not path.is_file() or path.name.startswith("."):
            continue
        with path.open() as stream:
            for line in stream:
                event = json.loads(line)
                if event["Event"] == "SparkListenerJobStart":
                    group = (event.get("Properties") or {}).get("spark.jobGroup.id")
                    if group in groups:
                        for stage in event["Stage IDs"]:
                            stage_groups.setdefault((path, stage), set()).add(group)
                elif event["Event"] == "SparkListenerTaskEnd" and event["Task End Reason"]["Reason"] == "Success":
                    stage = (path, event["Stage ID"])
                    metrics = event.get("Task Metrics", {})
                    read = metrics.get("Shuffle Read Metrics", {}).get("Total Records Read", 0)
                    info = event["Task Info"]
                    if read:
                        stages.setdefault(stage, []).append((read, info["Finish Time"] - info["Launch Time"]))
    results = {}
    for group, canonical_count in groups.items():
        candidates = [(stage, tasks) for stage, tasks in stages.items() if group in stage_groups.get(stage, ())]
        # With AQE off, the explicit store repartition is the last stage to
        # read the full canonical sales set. The earlier ID shuffle can tie it.
        full_reads = [(stage, tasks) for stage, tasks in candidates
                      if sum(read for read, _ in tasks) == canonical_count]
        stage, tasks = max(full_reads, key=lambda item: item[0][1])
        durations = [duration for _, duration in tasks]
        results[group] = dict(stage_id=stage[1], nonempty_tasks=len(tasks),
                              shuffle_records=sum(read for read, _ in tasks),
                              max_task_shuffle_records=max(read for read, _ in tasks),
                              max_task_ms=max(durations), median_task_ms=statistics.median(durations))
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--cores", required=True, type=int, choices=(1,2,4,8))
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--stream-rates", nargs="+", type=int)
    parser.add_argument("--stream-batches", type=int, default=3)
    args = parser.parse_args()
    args.results.parent.mkdir(parents=True, exist_ok=True)
    log_dir = args.results.with_suffix(".events")
    log_dir.mkdir(exist_ok=False)
    spark = (
        SparkSession.builder.appName(f"ShopFast local[{args.cores}]")
        .config("spark.sql.adaptive.enabled", "false")
        .config("spark.sql.shuffle.partitions", "64")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.eventLog.enabled", "true")
        .config("spark.eventLog.compress", "false")
        .config("spark.eventLog.dir", log_dir.resolve().as_uri())
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    try:
        if spark.sparkContext.master != f"local[{args.cores}]":
            raise RuntimeError(f"Expected local[{args.cores}].")
        if args.stream_rates:
            rows = [result for rate in args.stream_rates
                    for result in run_streaming(spark, args.directory, rate, args.stream_batches)]
        else:
            rows = run_batch(spark, args.directory, args.cores, args.repeats)
    finally:
        spark.stop()
    groups = {row["group"]: row["sales_count"] for row in rows if row["experiment"] == "E4"}
    details = read_stage_tasks(log_dir, groups) if groups else {}
    for row in rows:
        row.update(details.get(row.get("group"), {}))
    args.results.write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    main()

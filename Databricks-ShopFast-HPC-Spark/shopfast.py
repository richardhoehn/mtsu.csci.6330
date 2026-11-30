"""Synthetic ShopFast Bronze, Silver, and Gold transformations for local PySpark."""
import argparse
import json
from pathlib import Path

from pyspark.sql import SparkSession, functions as F

STORES = 500
INPUT_SHARDS = 8
EPOCH_SECONDS = 1764547200


def sales_events(data, skew=True, duplicates=True, late_seconds=10800):
    """Produce deterministic, replayable integer-cent sales and arrival times."""
    data = data.withColumnRenamed("id", "sale_id")
    key = F.pmod("sale_id", F.lit(STORES + 19))
    store = F.when(key < 20, 0).otherwise(key - 19) if skew else F.pmod("sale_id", F.lit(STORES))
    event = F.lit(EPOCH_SECONDS) + F.pmod(F.xxhash64("sale_id", F.lit(41)), F.lit(7 * 86400))
    data = data.select(
        "sale_id",
        store.cast("int").alias("store_id"),
        event.alias("event_seconds"),
        (F.pmod(F.xxhash64("sale_id"), F.lit(19801)) + 200).alias("amount_cents"),
    ).withColumn(
        "arrival_seconds",
        F.col("event_seconds") + F.when(F.pmod("sale_id", F.lit(100)) == 7, late_seconds).otherwise(0),
    )
    copies = F.when(F.pmod("sale_id", F.lit(50)) == 0, 2).otherwise(1) if duplicates else F.lit(1)
    return (
        data.withColumn("copy_id", F.explode(F.sequence(F.lit(1), copies)))
        .withColumn("arrival_seconds", F.col("arrival_seconds") + F.col("copy_id") - 1)
        .drop("copy_id")
    )


def store_dimension(spark):
    return spark.range(STORES).select(
        F.col("id").cast("int").alias("store_id"),
        F.pmod("id", F.lit(5)).cast("int").alias("region_id"),
    )


def silver_sales(bronze, stores):
    # Retries have identical business fields. Preserve the first recorded arrival.
    canonical = bronze.groupBy("sale_id", "store_id", "event_seconds", "amount_cents").agg(
        F.min("arrival_seconds").alias("first_arrival_seconds")
    )
    return canonical.join(F.broadcast(stores), "store_id", "inner")


def gold_sales(silver):
    return (
        silver.withColumn("window_start_seconds", F.floor(F.col("event_seconds") / 900) * 900)
        .groupBy("store_id", "region_id", "window_start_seconds")
        .agg(F.sum("amount_cents").alias("sales_cents"), F.count("*").alias("sales_count"))
    )


def generate(spark, destination, unique):
    if unique <= 0 or unique % INPUT_SHARDS:
        raise ValueError("Use a positive number of unique sales divisible by eight.")
    batch_size = unique // INPUT_SHARDS
    for part in range(INPUT_SHARDS):
        start = part * batch_size
        bronze = sales_events(spark.range(start, start + batch_size, numPartitions=4))
        bronze.write.mode("errorifexists").parquet(str(destination / "bronze" / f"shard-{part:02}"))


def bronze_input(spark, destination, shards=INPUT_SHARDS):
    paths = [str(destination / "bronze" / f"shard-{part:02}") for part in range(shards)]
    return spark.read.parquet(*paths)


def materialize(spark, directory):
    bronze = bronze_input(spark, directory)
    silver_sales(bronze, store_dimension(spark)).write.mode("overwrite").parquet(str(directory / "silver"))
    silver = spark.read.parquet(str(directory / "silver"))
    gold_sales(silver).write.mode("overwrite").parquet(str(directory / "gold"))


def validate_layers(spark, directory):
    bronze = bronze_input(spark, directory)
    received = bronze.agg(
        F.count("*").alias("raw_rows"),
        F.countDistinct("store_id").alias("stores"),
    ).first().asDict()
    silver = spark.read.parquet(str(directory / "silver"))
    canonical = silver.agg(
        F.count("*").alias("unique_sales"),
        F.countDistinct("sale_id").alias("unique_ids"),
        F.sum("amount_cents").alias("silver_cents"),
        F.count(F.when(F.col("first_arrival_seconds") - F.col("event_seconds") > 7200, 1)).alias("late_sales"),
    ).first().asDict()
    gold = spark.read.parquet(str(directory / "gold")).agg(
        F.count("*").alias("gold_rows"),
        F.sum("sales_count").alias("gold_sales"),
        F.sum("sales_cents").alias("gold_cents"),
    ).first().asDict()
    if canonical["unique_sales"] != canonical["unique_ids"] or canonical["unique_sales"] != gold["gold_sales"]:
        raise ValueError("Unique sales counts disagree across Silver and Gold.")
    if canonical["silver_cents"] != gold["gold_cents"]:
        raise ValueError("Silver and Gold cent totals disagree.")
    print("SHOPFAST_VALIDATION", json.dumps({**received, **canonical, **gold}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("generate", "layers", "verify"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--unique", type=int, default=10_000_000)
    args = parser.parse_args()
    spark = SparkSession.builder.appName(f"ShopFast {args.command}").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    try:
        if args.command == "generate":
            generate(spark, args.directory, args.unique)
        elif args.command == "layers":
            materialize(spark, args.directory)
        else:
            validate_layers(spark, args.directory)
    finally:
        spark.stop()

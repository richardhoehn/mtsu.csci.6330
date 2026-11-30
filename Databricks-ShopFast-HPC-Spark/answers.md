# ShopFast Real-Time Retail Data Platform

Richard Hohen · PhD student · Middle Tennessee State University · CSCI-6330

For 500 stores, I propose a replayable Kafka log with separate fraud, provisional dashboard, and finance paths. The design sizes a conservative 10× burst at 4,460 events/s and 34.66 MB/s. A local PySpark prototype measures scaling for a 10-million-sale workload. Production capacity, bytes on the wire, recovery, and SLA budgets are engineering estimates to validate on a deployed load test.

## Part 1 · Workload sizing

The POS source sends one event per sale. I interpret the ambiguous 4 KB as per line item, so eight items give a 32 KB sale event. The alternative 4 KB per sale would lower total burst traffic to 6.66 MB/s. The peak sale rate is 500 × 12 × 60 / 3,600 = 100 sales/s, or 800 line items/s. The sensor peak is 500 × 4 / 10 = 200 readings/s. I apply 10× to every source as a capacity envelope. Fixed sensor cadence would keep sensors at 200/s and lower total burst load to 2,660 events/s and 33.76 MB/s.

| Source | KB/event | Peak/s | Burst/s | Peak MB/s | Burst MB/s | Peak TB/yr | Burst TB/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| POS | 32 | 100 | 1,000 | 3.200 | 32.00 | 100.915 | 1,009.152 |
| Card authorization | 1 | 120 | 1,200 | 0.120 | 1.20 | 3.784 | 37.843 |
| Traffic sensors | 0.5 | 200 | 2,000 | 0.100 | 1.00 | 3.154 | 31.536 |
| Workforce | 1 | 5 | 50 | 0.005 | 0.05 | 0.158 | 1.577 |
| Vendor settlements | 2 | 20 | 200 | 0.040 | 0.40 | 1.261 | 12.614 |
| Reference changes | 1 | 1 | 10 | 0.001 | 0.01 | 0.032 | 0.315 |
| Total | | 446 | 4,460 | 3.466 | 34.66 | 109.304 | 1,093.038 |

I assume 1.2 authorizations per sale, vendor settlements at 20% of POS, and envelope peaks of 5 workforce and 1 reference updates per second. Event sizes other than POS are assumptions for serialized, tokenized events. MB and TB use decimal units. The annual columns multiply the sustained rate by 31,536,000 seconds and are ceilings. Thirty 3-hour bursts above continuous normal peak add 10.107 TB/yr, giving 119.411 TB/yr raw and 238.821 TB for two years. An assumed 2:1 compression ratio would give 119.4 TB compressed Bronze for two years before replicas, snapshots, Silver, and Gold. Budget 150 TB for Bronze with 25% space headroom; size the other layers from compression and compaction tests. Acknowledgments, TLS, and replication add traffic separately.

## Part 1 · Parallel decomposition and speedup

| Stage | Independent unit | Communication or barrier |
| --- | --- | --- |
| Ingest | Kafka partition with its own offset cursor | Broker replication and checkpoint commits |
| Deduplicate | Canonical business ID or a hash partition of IDs | Shuffle to co-locate keys, plus persistent state or commit |
| Enrich | Input partition with a versioned lookup | Broadcast a small reference snapshot; shuffle large joins |
| Aggregate | Local partial per store, window, and salt | Shuffle and final combine by unsalted store and window |
| Serve | Store cache key or query scan partition | Cache replication; distributed SQL reduce and commit |

Use source-local ordering keys in Kafka, such as store and register for POS, store and device for sensors, and token for authorizations. Kafka preserves offset order per partition. Business event time and sequence still matter during replay. Make canonical IDs the deduplication keys, then use store/window plus a deterministic salt for hot aggregation and remove the salt in a second reduce. One 20× store is about 20/519 = 3.85% of this modeled load. Twelve register lanes distribute its POS work. A stage with P ready partitions on N slots runs at most min(P, N) tasks simultaneously. Extra partitions raise task overhead and do not solve an unsplittable hot key.

Before measurement I assume serial fraction s = 0.12, allowing about 12% for coordination, barriers, and final combination. Amdahl gives 1 / [s + (1 − s)/N] for fixed data. Gustafson gives N − s(N − 1) when the workload grows with the core count.

| Cores | 4 | 8 | 16 | 32 | 64 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Amdahl | 2.94 | 4.35 | 5.71 | 6.78 | 7.48 |
| Gustafson | 3.64 | 7.16 | 14.20 | 28.28 | 56.44 |

The holiday workload fits scaled-size reasoning because more events arrive in the same decision interval. Amdahl is appropriate for replaying a fixed log segment. A 10× demand increase still requires measured per-stage capacity and partition headroom. Neither prediction is an SLA.

## Part 2 · Production architecture

![ShopFast production architecture](architecture.svg)

*Figure 1.* A single durable event history feeds independent operational and accounting consumers. The loopback prototype exercises the sales transformations. Kafka, cloud Delta, and serving SLA budgets describe the proposed deployment.

## Part 2 · Component sizing and target coverage

Kafka topics are pos, auth, traffic, workforce, vendor, and reference. Assume each tested partition safely handles 250 events/s and 2 MB/s. At 65% utilization the admissible rate is 162.5 events/s and 1.3 MB/s. Taking the larger rounded-up quotient gives baseline minima 25, 8, 13, 1, 2, and 1. I allocate 64/8/16/4/4/2, with POS headroom for concentrated reconnect replay and twelve separate lanes for the busiest store. RF=3, acks=all, min ISR=2, idempotent producers, and a durable device outbox cover retries and leader failover [1]. Seven days at peak plus one 3-hour burst is 2.43 TB unreplicated or 7.30 TB replicated. A 10 TB log allocation allows about 37% headroom at that envelope. Scale broker capacity and add partitions with a controlled key migration.

| Job / state | Trigger | Worker slots peak / burst | Assumed burst service and offered load |
| --- | --- | --- | --- |
| Bronze offset log | 2 s Spark microbatch | 4 / 32 | 12,800/s and 64 MB/s vs. 4,460/s and 34.66 MB/s |
| Live seen IDs, windows | 1 s Spark microbatch | 8 / 24 | 6,000/s vs. 3,050/s |
| Fraud rules, token state | Kafka Streams record flow | 4 / 8 | 2,400/s vs. 1,200/s |
| Silver canonical keys | 60 s incremental MERGE | 8 / 32 | 6,400/s vs. 4,460/s |
| Vendor, dirty Gold keys | Reserved jobs, ≤60 s poll | 4 / 4 | 800 vendor rows/s vs. 200/s |

Slots are modeled vCPU equivalents. Capacity factors are assumed to be 400 events/s and 2 MB/s per Bronze slot, 250/s live, 300/s fraud, and 200/s Silver or vendor. Verify each rate with serialized events, event-time state and sink commits. Scale stateless readers from Kafka lag, reserve warm fraud workers and changelog standbys, and provision the holiday Spark slot bands in advance. Restart Spark from durable checkpoints; a broker leader shift and worker replacement consume reserved headroom.

Store UI allocation totals 4.20 s at p95 design envelope (0.40 edge + 0.25 Kafka + 1.00 wait + 1.20 compute + 0.55 sink + 0.80 client). Target ordinary batches below 0.8 s to avoid overruns at the 1 s trigger. Fraud totals 0.90 s at p99 allocation (0.15 ingress + 0.15 log + 0.35 rules/transaction + 0.25 relay). Test actual end-to-end percentile distributions, including retries. Vendor budget is ≤10 s routing/Bronze + 1 min poll + 6 min work + 30 s publish = 7 min 40 s after arrival. Exact totals publish when source and finance control manifests reconcile.

## Part 2 · Storage, serving and design alternatives

| Layer / reader | Format and layout | Durability and scale |
| --- | --- | --- |
| Bronze / ETL and replay | Delta by ingest day; original sanitized envelope, source timestamp, topic, partition, offset, schema version | Immutable ingest; replay log within 7 days and Bronze within 2 years |
| Silver / operations and finance | Delta canonical facts keyed by source business ID and version; cluster on event date and store | Idempotent MERGE, dedup and quarantine; independent capacity for corrections |
| Gold / BI and finance | Delta store × 15-min and store/day/currency tables; liquid-cluster by business date and store [4] | Recompute touched keys from canonical rows and upsert exact replacement totals |
| Provisional cache / dashboard | Store/window value plus source cutoff and revision | Absolute idempotent upserts; repopulate cache from Gold and replay the live tail |
| Fraud output / authorized relay | Kafka alert topic keyed by deterministic alert ID | Transactional offsets/state/output [2]; relay keeps a durable delivery key |

90 days × 500 stores × 96 windows = 4.32M Gold rows. At 150 bytes per row this is about 648 MB before projection and compression. Allocate 2 s for scan (≥324 MB/s aggregate without skipping) and 1 s for planning, aggregation, and transfer. Start with a warm dedicated SQL warehouse, compact to roughly 256 MB where possible, and load-test cold/warm p95 at representative concurrency. Use narrower date/store filters and dashboard cache for recurring queries.

Replace PAN with a processor token at the edge. Keep PAN and CVV out of the platform. Restrict tokenized authorization and raw/quarantine data to named service principals and fraud/data-engineering roles. Managers see store aggregates and finance sees scoped reconciliation. Enforce TLS and role-based access. Capture Delta lineage in Unity Catalog [5] and log Kafka offsets, source schemas, run IDs, and output table versions for external traceability.

| Rejected design | Latency | Correctness | Complexity and cost |
| --- | --- | --- | --- |
| Nightly batch warehouse only | Misses same-shift dashboards and fraud | Easy finance control totals | Low continuous spend; operational targets fail |
| Full Lambda with duplicate batch and stream business logic | Can meet hot path with a separate service | Two implementations may diverge | Higher compute/storage and duplicated code |
| One Spark microbatch for every target | Simpler operationally | Centralizes transformations | Fraud tail latency competes with joins, retries, and batch commits |

The selected log-and-replay design keeps one authoritative fact history. Separate fraud and provisional views serve latency goals. Finance reconciles from the same versioned facts.

## Part 3 · Correctness under failure

**Late data.** Use event time for 15-minute buckets and arrival time for latency and triage. A 45-minute live watermark allows a 30-minute disconnect plus 15 minutes of jitter. Reject implausible future timestamps before watermarks. At 3,050 events/s, 45 minutes retains up to 8.235M entries. At 160 bytes each this is about 1.32 GB of ID state, with a 2× (2.64 GB) budget for runtime overhead and restore. About 2,000 stateful store/windows at 256 bytes add 0.51 MB before storage overhead. Vendor rows bypass live watermark eviction. Records older than the cutoff remain in Bronze, and the correction job MERGEs the canonical keys, re-aggregates affected windows, and writes absolute totals. Incremental Delta change data feed identifies dirty keys. Apply correction snapshots in increasing source-version order and compare versions at the serving sink to preserve correctness across retries. The cost is extra Delta reads, state storage and replay I/O.

**Duplicates and exact totals.** POS key = (store, terminal, sale UUID), auth key = processor authorization ID, sensor key = device and firmware epoch plus sequence, workforce key = source punch ID, vendor key = source settlement line ID and version. Bronze identifies retries by durable topic/partition/offset, and Silver deduplicates across offsets by business ID. Pre-collapse each MERGE source. Resolve updates by monotonic source version; quarantine conflicting same-version rows. Use integer cents per currency, a defined store business date, and corrections/refunds as versioned rows or explicit reversals. Publish daily exact totals only after every store/vendor control manifest is complete and finance balances. Re-read the same input offsets after failure; Bronze transactional writes and Silver/Gold idempotent absolute updates tolerate repeated commits. Kafka fraud emits exactly-once within Kafka [2]; external delivery requires a durable unique alert ID and explicit retry contract. Recovery can repeat compute and I/O.

**Schema evolution.** Keep raw sanitized envelopes and schema version in Bronze. Compare against registry versions, parse in Silver with explicit numeric and NULL semantics, and accept reversible integer-to-decimal conversion into fixed precision. Route malformed or out-of-range records to quarantine with an offset and reason. Keep NULL as unknown where permitted; require an explicit resolution for finance-critical fields. Reparse Bronze after fixing the contract, at the cost of retained storage and extra compute.

**Executor, driver, store.** Retry lost executor tasks from shuffle lineage or rerun the stage. Restart the driver using persistent offsets/state and sink versions; assume 60 s interruption and budget another 60 s to re-establish service if needed. A 30-minute blackout at the busiest store creates about 309,364 events including all-source capacity allowance. At an additional replay rate of 1,250/s, drain takes about 248 s after reconnect, leaving 52 s for connection and catch-up bookkeeping. POS alone needs about 9 MB/s replay. Provision about 150 Mb/s store uplink and at least 5 GB durable local spool for this fault case. Dedup makes retransmission safe. More stores offline simultaneously require a larger allowance or longer recovery.

## Part 4 · Performance engineering

**Backlog and bursts.** Use durable Kafka backlog, a tested maxOffsetsPerTrigger cap (e.g., 14,000 for a 2 s Bronze trigger and 5,200 for the 1 s live job), and autoscaling on lag and batch duration. The cap is subordinate to sustainable byte capacity and must be tuned with the 32 KB POS payload. A 60 s burst outage queues 267,600 events. At 64 MB/s and the burst mix of 7.77 KB/event, Bronze compute is bounded to about 8,236/s, while the 14,000-offset cap reduces effective service to 7,000/s. The remaining 2,540/s drains the backlog in 105 s. With a 60 s interruption and 60 s restart, recovery is about 225 s from failure. Live drains 183,000 / (5,200 − 3,050) ≈ 85 s, or 205 s from failure with the same interruption and restart. Check recovery time, Kafka lag, duplicate IDs, and reconciliation after failure injection. Avoid testing simultaneous replay and broad outage as if they were independent headroom.

**Skew and joins.** In Spark UI inspect max vs. median task duration, shuffle bytes, and spill. Salt a hot store into 16 deterministic subkeys for commutative sums, then merge by the original key. For large joins use AQE skew-join splitting and compare task tails and the final plan. AQE skew join addresses qualifying joins; it does not by itself split a hot aggregation key. Broadcast the 500-store dimension if observed serialized size is comfortably below the executor memory and broadcast threshold. Keep rapidly changing or high-cardinality references versioned and exchange them with a sort-merge join when needed [3].

**Layout and BI.** Day partitions on large, immutable Bronze support incremental scans. For mutable managed Gold, use date/store liquid clustering, data-skipping statistics and compaction [4]. Avoid one tiny partition per store or a partition key with uncontrolled cardinality. Compare files read, bytes scanned, SQL cold-cache p95, and MERGE amplification before and after optimizing. Serve dashboards from an operational cache rather than running 90-day SQL on every refresh.

**Cost.** The worker-slot budget is 28 at normal peak and 100 at the burst envelope. A 30-day month at 100 always on uses 72,000 slot-hours. With 90 hours at burst and 630 at normal peak, 28 × 630 + 100 × 90 = 26,640 slot-hours, a 63% reduction on this worker-only model. Broker storage, idle capacity, driver, BI, egress, and standby costs require separate estimates. Measure actual cluster uptime, cloud billing and throughput under sustained load before selecting a policy.

## Part 5 · Prototype and core scaling

**Setup.** Apple M1 Max with 8 performance cores and 2 efficiency cores, 32 GB RAM, macOS 26.7.3, Spark 3.5.4, Java 17.0.16, Python 3.10.9, 6 GB driver heap, UTC, and AQE off. For E1 and E2, use 64 shuffle partitions and the median of two trials per core setting after an excluded warm-up. Startup and Bronze generation are outside the timer. The action reads local Parquet and computes through Gold totals. Physical Silver and Gold writes were validated separately. OS caching and heterogeneous cores can affect small runs.

![Strong and weak scaling results](results/scaling.png)

| Spark slots | E1 seconds | Speedup | Efficiency | Karp–Flatt e | E2 sales | E2 seconds | E2 seconds/slot |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 12.820 | 1.00× | 100.0% | Undefined | 1.25M | 2.900 | 2.900 |
| 2 | 7.221 | 1.78× | 88.8% | 0.126 | 2.50M | 2.391 | 1.196 |
| 4 | 4.022 | 3.19× | 79.7% | 0.085 | 5.00M | 2.837 | 0.709 |
| 8 | 2.753 | 4.66× | 58.2% | 0.103 | 10.00M | 2.753 | 0.344 |

Speedup is T1/TN. Efficiency is speedup divided by N. Karp–Flatt e = (1/S − 1/N) / (1 − 1/N), undefined at N = 1. At eight slots, 4.66× exceeds the fixed-size 4.35× prediction with s = 0.12 and falls short of ideal 8×. The apparent serial fraction varies from 8.5% to 12.6% and includes overhead. Gustafson predicts 7.16× for a scaled workload at eight slots. E2 wall times stayed near 2.4–2.9 s over an eightfold input increase. E2 uses a different workload size at each N, so the fixed-size E1 speedup cannot be used as an E2 comparison. The eight-slot E2 run shares E1 trials because their inputs are identical.

## Part 5 · Shuffle skew and streaming results

![Shuffle partition scaling, skew, and streaming results](results/processing.png)

| E3 shuffle partitions | 16 (2N) | 64 | 200 | 2,000 |
| --- | ---: | ---: | ---: | ---: |
| Elapsed seconds | 1.807 | 2.753 | 7.006 | 68.606 |
| Successful tasks | 49 | 145 | 417 | 4,017 |

**E3.** Two shuffles turned the 2,000-partition setting into 4,017 completed tasks, about 82× the task count at 16. The job took about 38× as long. Task count is a proxy for scheduler overhead and does not measure how much elapsed time was spent scheduling. The 64-partition result reuses the two E1 trials. Other E3 settings have one measured run each and appear later in the same application.

**E4.** The Spark History Server UI API reported median/maximum task durations of 31/157 ms for stage 33 and 58/152 ms for stage 38. With salting, maximum records read by any task fell from 423,896 to 308,287 (−27.3%). The max/median duration ratio fell from about 5.1 to 2.6. The job still rose from 2.686 to 3.010 s, which is consistent with the extra exchange and higher median task time. Both variants matched all cent and row checks. The plot uses exact event-log medians (30.5 and 58 ms). Spark UI reports 31 ms at its median quantile.

**E5.** A two-second rate-micro-batch trigger ran with eight local slots and persisted one Gold fragment per trigger. The maximum of three timed batches after warm-up had to be at most two seconds. At 2M offered events/s, median and max trigger times were 1.057 and 1.150 s. At 4M, they were 1.814 and 2.113 s, and at 8M they were 3.093 and 3.520 s. The highest tested rate with no observed overrun was 2M/s. This measures a generated, narrow, local stream with no Kafka, cross-trigger duplicate state, or network sink. It is a short capacity experiment.

**Core estimate.** Naively dividing the local passing rate by eight yields 250,000 synthetic events/s per slot, which would suggest one slot for 4,460/s. Real 32 KB events, replicating brokers, and transactional sinks make that extrapolation unsuitable for deployment. The production estimate uses the separate per-stage budgets from Part 2 and provisions 100 total worker slots at burst. Treat this as the first configuration to load-test.

## Reproduction and AI disclosure

The local prototype stores Bronze, Silver and Gold as Parquet. It uses a fixed seed through deterministic arithmetic, eight input shards, 500 stores, integer cents, 10,000,000 unique sales and 200,000 exact business retries with alternate arrival time. Exactly 100,000 distinct sales arrive three hours late in the synthetic event fields. The batch includes them by event time. The prototype benchmarks narrow generated records and does not emulate full 32 KB POS payloads, cross-node networking, fraud delivery, or transactional cloud Delta.

| Reproduction step | Expected evidence |
| --- | --- |
| Generate Bronze | Eight shards, 10,200,000 rows including retries |
| Materialize Silver and Gold | 10,000,000 distinct sales and consistent cent totals |
| Run E1 through E5 | Timing JSON, Spark event logs and repeatable plots |
| Validate a production trial | Sustained rates, real payload sizes, end-to-end percentiles, fault injection, and finance manifests |

For the eight-minute presentation, use 1 minute for the 500-store problem, 1.5 for the burst sizing, 2 for the architecture and resilience, 2 for the measurements, and 1.5 for the most surprising result and its limits. Demonstrate a local Spark result and describe how the production replay path would correct a late vendor record.

**AI assistance disclosure.** I used ChatGPT Codex to help draft the architecture and explanations, derive and check the workload calculations, implement the PySpark prototype, execute and interpret the local benchmarks, and prepare this report and its figures. The production assumptions and locally measured results are identified separately.

### References

[1] Apache Kafka, [Design and replication](https://kafka.apache.org/40/design/design/).

[2] Apache Kafka Streams, [Processing guarantees and configuration](https://kafka.apache.org/43/streams/developer-guide/config-streams/).

[3] Apache Spark, [SQL performance tuning and AQE](https://spark.apache.org/docs/3.5.8/sql-performance-tuning.html) and [Structured Streaming programming guide](https://spark.apache.org/docs/3.5.8/structured-streaming-programming-guide.html).

[4] Databricks, [Liquid clustering](https://docs.databricks.com/aws/en/delta/clustering) and [Data skipping](https://docs.databricks.com/aws/en/tables/data-skipping).

[5] Databricks, [Unity Catalog lineage](https://docs.databricks.com/aws/en/data-governance/unity-catalog/data-lineage).

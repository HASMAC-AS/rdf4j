# Elastic morsel execution: verification and measurements

## Outcome

The implementation passes the full reactor quick build and the selected LMDB verification suite: **1,269 tests across 85 classes, zero failures, zero errors and zero skips**. The new regressions were observed failing before their corresponding production fixes. The complete compact failure record and final success summary are in [initial-evidence.txt](../../initial-evidence.txt).

The scheduling objective is demonstrated: a later query can retain worker state and use parallel execution while the first query still owns an open, paused result. Workers waiting for output, shared native state or other workers release their CPU allocation. The benchmark does **not** establish a general throughput improvement. Its later-query latency results and combined completion times must be considered separately.

## Build and tests

The baseline is `68799c9526893999a6b97cd6bbd8477039ed4da8`, shared upstream/fork main when the branch was created. Validation used OpenJDK 25.0.5+8 and Maven 3.9.16. The final root quick install passed in 1 minute 53 seconds. Selected LMDB `verify` passed in 2 minutes 56 seconds. Spotless found no formatting changes required, and copyright/SPDX/Codex signature checks passed.

The final command, from the repository root with JDK 25 and Maven available, was:

```sh
python3 .codex/skills/mvnf/scripts/mvnf.py core/sail/lmdb --retain-logs -- \
  -DskipITs \
  '-Dtest=*Parallel*Test,*Morsel*Test,*Worker*Test,*Snapshot*Test,LmdbSailStoreTest,LmdbNativePropertyPathTest,LmdbNativeTypeMatrixTest,LmdbNativeWildcardPredicateBatchTest,LmdbNativeDistinctRootCountTest,LmdbNativeDatatypeHistogramTest,LmdbNativeRunCountHistogramTest,NativeCancellationTokenTest,NativeExecutionContextTest,LmdbNativePrefixRunsSubmissionTest,LmdbNativeExistsIntersectionLifecycleTest,LmdbNativeElasticTaskAdmissionTest,LmdbNativeWorkSchedulerTest,LmdbNativeQueuedAdmissionCancellationTest,LmdbNativeSharedStateSchedulingTest,LmdbNativeCoordinatorCancellationTest,TripleStoreTest,TxnManagerTest,TripleStoreAutoGrowTest,TripleStoreGrowthAtomicityTest,TripleStoreVirtualCursorTest'
```

This is a selected module verification, not a claim that every RDF4J test or integration test was run. The mvnf workflow first performs the full reactor `-Pquick install`, then the selected module `verify`, using `.m2_repo`.

Coverage includes global CPU bounds and query fairness; nested scheduler scopes; backpressure; query/worker/producer ownership; partial submissions; cancellation before CPU admission and after an interrupt is consumed; shared native-state publication and failure identity; native cursor and cursor-counter retirement; IR and packed execution; aggregation memory limits; exact property-path result/context handling; ordinary commit visibility; snapshot invalidation; map growth; transaction and cursor cleanup.

## Benchmark method

The command-line harness is [LmdbNativeMorselSchedulingBenchmark.java](../../core/sail/lmdb/src/test/java/org/eclipse/rdf4j/sail/lmdb/evaluation/LmdbNativeMorselSchedulingBenchmark.java). It uses public APIs available in the baseline. Both variants use the same dependencies and compiled harness; only the LMDB implementation classpath entry differs. The baseline serial follower runs outside its two reserved parallel workers, whereas the candidate follower shares the two managed CPU leases with the first query. The comparison therefore includes changed admission and resource allocation, not only scheduler overhead. The baseline jar was preserved before any production edits and has SHA-256 `00552f869ae47532c4537ac9366646abdce7e57b405aa18bef894fa6c2970e37`.

Each fresh JVM exposes four processors via `-XX:ActiveProcessorCount=4`, uses `-Xms512m -Xmx2g`, and sets the native parallel worker CPU budget to two. The candidate retained-context budget is eight. The fixture produces 100,000 rows for the large two-pattern query and 12,500 for the later query. The paused-consumer scenario adds a deliberate 100 ms application pause after the large query's first row. Timing includes connection creation, parsing/planning, iteration, materialization and cleanup; it excludes fixture loading and the separate execution-route probes.

A route probe while the first result was paused consistently reported:

- Baseline: `nestedLoop` for the later query.
- Candidate: `parallelPipelines(workers=2,rangePartitioned=3)` for the later query.
- Both variants: `parallelPipelines(workers=2,rangePartitioned=8)` for the isolated large query.

The route probes are separate diagnostic executions. All measured overlapping-query samples observed the leader still incomplete when the later query started; every timed sample verifies the expected row count and result digest. Overlap does not prove both queries were simultaneously CPU busy for the complete measurement.

### Primary ABBA comparison

Four sequential fresh JVMs ran baseline A, candidate A, candidate B and baseline B. Each scenario used seven warm-up queries and eleven measured samples per JVM. The table pools the 22 samples per variant/scenario; those samples come from only two JVM replications per variant, not 22 independent environments. Lower latency is better; a positive change is slower.

| Metric | Baseline (ms) | Candidate (ms) | Candidate change |
| --- | ---: | ---: | ---: |
| Single large query | 138.964 | 155.103 | +11.6% |
| Later query, busy leader | 28.549 | 27.294 | -4.4% |
| Both queries complete, busy leader | 133.666 | 141.712 | +6.0% |
| Later query, paused leader consumer | 25.281 | 19.305 | -23.6% |
| Both queries complete, paused leader consumer | 229.700 | 223.509 | -2.7% |

### Longer-warm-up check

Because the primary runs varied materially between JVMs, a further candidate-then-baseline pair used 30 warm-up queries and 15 measured samples per scenario. These measurements are reported separately rather than pooled with the primary comparison.

| Metric | Baseline (ms) | Candidate (ms) | Candidate change |
| --- | ---: | ---: | ---: |
| Single large query | 160.892 | 113.650 | -29.4% |
| Later query, busy leader | 31.980 | 29.397 | -8.1% |
| Both queries complete, busy leader | 129.516 | 186.265 | +43.8% |
| Later query, paused leader consumer | 24.907 | 24.080 | -3.3% |
| Both queries complete, paused leader consumer | 224.263 | 294.393 | +31.3% |

The longer-warm-up pair reversed the isolated-query direction, while candidate combined completion times were substantially slower. The paused follower remained faster, but by much less. These data support the execution/admission change and show mixed latency outcomes; they do not isolate a cause or establish a stable production speedup. The candidate's longer-warm-up paused leader remains slower even after the later query finishes, so fair sharing alone does not explain that regression. Pair completion time is not a steady throughput measurement. In particular, the slower combined times must not be omitted when discussing the feature. This shared execution environment, small two-pattern workload and limited number of JVM runs are inadequate for a broad performance claim. Representative production workloads and profiling are still needed before making a throughput claim or tuning the default context multiplier. Isolated queries run on the main caller thread; leaders in concurrent scenarios run on the reusable request thread. Their different histories and the fixed scenario order mean isolated times cannot be subtracted from pair times to infer scheduler cost.

[All 222 measured samples](elastic-morsel-benchmark.csv) are retained, including the unfavorable results. Earlier exploratory runs are excluded from these reported comparisons.

## Deliberate implementation limits

CPU scheduling is cooperative at explicit work boundaries. A long native call is not preempted. The worker CPU budget does not include query-thread producers, merges, sequential fallback or background storage work. Retained worker contexts remain separately bounded and existing memory/reader admission still applies.

Ordered adjacency runs can be split; cursor-only and unordered runs remain whole-node work. Final breadth-level sorting/merging and general aggregate reduction retain their existing synchronization boundaries. NUMA/core affinity and general rebinding of completed Janino kernels are not implemented. Existing per-worker prepared state is retained; the current one-shot kernel reset contract is preserved.

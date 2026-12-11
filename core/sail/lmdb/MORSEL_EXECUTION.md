# Cooperative native query execution

Native parallel pipelines retain their own snapshots, cursors, filter evaluators and buffers while sharing execution capacity with other queries. Workers claim input morsels, run their pipeline, then offer another query a scheduling turn at an explicit work boundary. A worker waiting for input, output space, another worker or aggregate consumption releases its CPU lease.

## Capacity and ownership

The limits apply across LMDB native execution in one JVM:

| Property | Default | Meaning |
| --- | --- | --- |
| `rdf4j.lmdb.parallel.threads` | Available processors minus one, at least one | Desired workers for a parallel operator; existing clamp of 0–64. |
| `rdf4j.lmdb.parallel.maxTasks` | Available processors plus one | Maximum concurrently computing native parallel workers; clamped to 1–65. |
| `rdf4j.lmdb.parallel.maxWorkerContexts` | Four times `maxTasks` | Maximum retained parallel worker contexts, including workers waiting for CPU or output; clamped to 1–260. |

Every operator still reserves its complete useful worker group before opening sibling readers. A group is no wider than `maxTasks`, and memory-ledger and reader-family admission can further restrict or decline parallel execution. The separate context limit lets later queries retain execution state while earlier queries use the CPU budget. Setting `maxWorkerContexts` equal to `maxTasks` restores the previous reservation ceiling.

The CPU budget covers native parallel workers. Query-thread producers, merges and sequential fallback are outside this budget. Context admission remains bounded and nonblocking; if it is exhausted, existing fallback rules apply. Several simultaneous operators from one evaluation can retain separate groups, but their shared evaluation ID gives them one scheduling identity.

`LmdbNativeWorkScheduler` queues runnable evaluations in round-robin order, with FIFO workers within each evaluation. A worker yields only when another evaluation is waiting. There is no dispatcher thread and no task/Future allocation for every morsel. Virtual threads preserve the logical worker's stack and thread-local state when it parks; the explicit scheduler, rather than the number of virtual threads, limits computation. Existing LMDB readers use `MDB_NOTLS`.

This is cooperative scheduling. Work boundaries and bounded result batches determine responsiveness; a single long native call or an unsplittable operation is not preempted. This change does not pin carriers to CPU cores or NUMA nodes.

## Blocking, cancellation and cleanup

Worker ownership is captured before dispatch. The captured query context is activated inside the existing failure/resource guards, then CPU admission is acquired. Native worker cleanup and captured-context settlement remain distinct. A cancelled Future is never treated as evidence that its native resources have stopped running.

`NativeWorkerWaits` keeps uncontended queue operations cheap and releases capacity for a blocking wait. Reacquisition after a queue or Future handoff cannot throw cancellation and lose a transferred page, partial result or task. Existing cancellation checks decide how that object is consumed or released. Cleanup waits continue until actual worker exit and preserve interrupt status.

The scheduler recognizes nested scopes belonging to the same evaluation. They share one CPU lease, keep their own cancellation authority, and close in order. Independent operators sharing an evaluation ID retain independent group-close lifetimes. Pipeline, prefix-run, wildcard and path helpers publish an operation-local stop before draining failed or interrupted dispatch, so workers queued for CPU do not wait for unrelated queries to finish. The enclosing query token remains authoritative for query cancellation.

Per-worker cursor polling counters are removed from query and inherited probe registries after the outermost captured activation closes. Virtual-worker SPO existence cursors are owned by their read transaction and retired by the transaction cursor pool when the sibling source closes; reusable platform-thread caches keep their existing lifetime.

## Snapshot and commit behavior

Opening a sibling family still verifies that every reader has the exact requested LMDB snapshot while holding the admission barrier. The family retains the parent read view and exact adjacency generation for its lifetime, including the dictionary epoch protecting values from that snapshot. The admission barrier is released once all readers have been checked.

Ordinary commits can therefore complete while workers continue reading the original snapshot. Native reads and reader close retain their operation-level map/reset barrier. Actual map growth can invalidate an old snapshot; readers report that invalidation instead of silently changing snapshots. Interrupted close still completes resource release and restores the interrupt flag.

## Graph frontiers

Path workers retain their sibling sources and probes across breadth-first levels. Within a level they claim bounded root ranges and, when every sibling adjacency view guarantees canonical neighbor/context order, bounded ranges within a high-degree node's neighbor run. A shared job carries a node key and ordinal range; each worker resolves its own opaque handle. Context filtering is clipped to the claimed raw range.

The discovered set is read-only during a level. Every worker finishes before the existing sorted merge/dedup step advances to the next level. Unordered and cursor-only adjacency retain whole-node processing because they do not supply the required offset-range contract. A narrow frontier can also admit parallel expansion when cheap run-size metadata shows enough adjacency work: the minimum is the greater of the configured frontier threshold and 8,192 raw edges. High-degree runs are split into 4,096-edge windows; root claims contain at most 256 nodes. This includes a query that starts at a single hub, without first decoding that hub on the coordinator.

## Kernel state

Packed workers keep their pipeline runtime across root claims. IR workers continue to retain bound producers, probes, adjacency views and compiled constructors where existing contracts permit it. General completed Janino kernels still have a one-shot bind contract: resumable registers, interpreter hook-site lists and cumulative work counters cannot be reused merely by calling `bind` again. This scheduling change preserves those contracts.

## Verification and measurement

Regression coverage includes later-query admission, global CPU bounds, query-level fairness, blocked output, nested cancellation, actual native worker exit, ordinary commits with old readers, forced map growth, interrupted close, high-degree path expansion, and failed/partially submitted EXISTS, prefix-run and wildcard helpers, queued-operation cancellation, and native cursor retirement.

`LmdbNativeMorselSchedulingBenchmark` is a command-line diagnostic in the evaluation test package. It runs the same public-API workload against either the baseline LMDB jar or candidate classes, verifies result digests and prints actual execution routes. It measures complete query latency for a single query, a later query during a running query, and a later query during a consumer pause. It prints raw samples, medians and P90 values; it imposes no timing assertion. Use identical JVM options and dependencies for paired runs. It is not a replacement for the repository's larger JMH workloads or measurements on a production NUMA machine.

The implementation plan and actual verification record are in `plans/lmdb-native-engine/elastic-morsel-execution.md` at the repository root.

## Recorded result

The full reactor quick build and selected LMDB `verify` pass: **1,269 tests, zero failures/errors/skips**. [Verification and all benchmark results](../../../plans/lmdb-native-engine/elastic-morsel-verification.md) include the complete test selection and both the primary ABBA comparison and longer-warm-up check. The later query can retain parallel execution while an earlier consumer is paused. Measured throughput is mixed, including slower combined completion times; no general speedup is claimed.

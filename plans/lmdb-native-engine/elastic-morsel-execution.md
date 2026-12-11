# Make native morsel execution cooperate across queries

This ExecPlan is maintained under `.agent/PLANS.md`. It is the implementation record for the user's request to implement the morsel-execution review on the HASMAC fork. The baseline is `68799c9526893999a6b97cd6bbd8477039ed4da8`, the shared HASMAC-AS/rdf4j and upstream main head on 11 December 2026. The working branch is `GH-0000-lmdb-elastic-morsel-execution`; no issue number was supplied.

## Purpose / Big Picture


A native analytical query should let other queries make progress at a morsel boundary, and a worker waiting for output space should release its CPU allocation. A morsel is a bounded piece of input processed through a native pipeline. The existing engine already has morsels, but reserves an entire worker group until completion. This work separates retained execution state from active CPU capacity, preserves worker-confined native resources, improves graph-frontier work distribution, and removes the unnecessarily long ordinary-commit barrier only after proving the replacement snapshot lifetime rules.

The observable outcomes are concurrent progress under a small native CPU budget, bounded output and cancellation without deadlocks, exact query results, skew-resistant path expansion, and ordinary commits proceeding while workers continue to read their original snapshot. Existing memory and reader-family admission remain authoritative. NUMA placement and parallel reduction are conditional on measurements; this change does not make unmeasured affinity decisions or weaken semantic fallback gates.

## Progress


- [x] (2026-12-11 22:34Z) Pin current fork and isolate branch.
- [x] Capture baseline and deterministic regression failures. Full reactor quick build passed; admission and both real commit cases failed with expected assertions (three tests, three failures, zero errors). See `initial-evidence.txt`.
- [x] Implement and verify fair scheduling and blocking release. Scheduler, blocked-output progress, nested state initialization and local queued cancellation all pass in the final selection.
- [x] Preserve snapshots without lifetime commit exclusion. Real commits pass with adjacency off/on; two forced map-growth checks and one interrupted-close check pass.
- [x] Distribute skewed frontier work dynamically. All five new path cases pass: unrestricted/context-filtered high-degree sharing, initial singleton hub, unordered-sibling fallback, and cheap singleton-tail coordinator execution.
- [x] Audit kernel reuse contracts and measure scheduling behavior. Safe existing reuse is retained. Four ABBA JVM runs and a two-JVM longer-warm-up check completed with exact result digests; all 222 measured samples are recorded. Performance is mixed, including slower combined completion times.
- [x] Verify integrated semantics and concurrent workloads. Full reactor quick install passed in 1:53; selected LMDB Maven verify passed 1,269 tests across 85 classes, zero failures/errors/skips, in 2:56. Formatting/header checks pass.
- [ ] (in_progress) Publish branch and complete reviewable handoff. Implementation, verification report, raw measured samples and patch evidence are complete; commit/push and artifact verification are the final steps.

## Surprises & Discoveries


The fork and upstream have advanced from the reviewed `96d5da70` to `68799c95`, which includes PR 6616's packed OPTIONAL and kernel fallback changes. The implementation must preserve those changes. The available shell defaults to JDK 21 and has no Maven in PATH; a cached JDK 25 and Maven distribution are available and used explicitly. A private copy of the populated Maven repository avoids modifying another task's dependencies.

The current native CPU reservation is also the lifetime limit on worker contexts. Merely adding a yield call cannot admit a later query when the first holds every reservation. The limits must be separate. Startup latches and bounded input/output queues must release CPU allocation before waiting; otherwise a worker group larger than the current available CPU capacity can deadlock at its own startup barrier.

## Decision Log


Use Java 25 virtual threads to retain a logical worker's call stack, thread-local query state and native cursor ownership while it yields execution capacity. CPU admission is controlled explicitly by a query-group scheduler; virtual-thread availability is not treated as permission for unbounded computation. The scheduler is internal and introduces no library dependency.

Keep a separate bounded budget for retained worker contexts, with memory ledgers and LMDB reader limits continuing to apply. The existing `rdf4j.lmdb.parallel.maxTasks` controls simultaneous native computation. A later query can obtain retained contexts even while the current CPU budget is in use. Query-group round-robin admission prevents a query with many waiting workers from receiving a disproportionate number of scheduling turns.

The snapshot barrier change is a separate milestone because ordinary commit publication, dictionary visibility, reset and map resizing have distinct lifetime requirements. A successful real commit concurrent with unchanged sibling results, plus retained resize and close safety, is required before accepting that change.

## Outcomes & Retrospective

Implementation and selected verification are complete. Full reactor quick install and LMDB verify pass, including 1,269 tests across 85 classes with zero failures/errors/skips. The scheduler admits later queries while earlier workers retain their state, releases CPU capacity on known dependency/backpressure waits, preserves resource/cancellation ownership, and dynamically distributes ordered high-degree path work. Ordinary commits no longer wait for the entire sibling snapshot family to close.

Six fresh benchmark JVMs verified result digests and showed the later paused-consumer query staying parallel on the candidate while the baseline fell back to nested loops. Primary ABBA medians improved that follower's latency by 23.6%, but single-query and combined completion times were slower in the pooled primary results. A longer-warm-up pair reversed isolated-query behavior and showed substantially slower candidate combined times. No general throughput win is claimed. The complete comparisons and limitations are in `elastic-morsel-verification.md`; all 222 measured samples are in `elastic-morsel-benchmark.csv`.

The earlier broad run's capacity/platform fixtures were migrated while retaining their assertions. Subsequent red regressions pinned queued stop, shared-state dependency waits, native cursor retirement and singleton-tail scheduling before the final green run. General kernel rebinding and NUMA affinity were deliberately excluded because their reset/locality contracts need separate evidence.

## Context and Orientation


Native query execution is in `core/sail/lmdb/src/main/java/org/eclipse/rdf4j/sail/lmdb/evaluation/`. `LmdbNativeParallelPipelines` owns the existing pool and task reservations. `LmdbNativeMorselExecutor` owns bounded packed output and worker lifetime. `LmdbNativePackedMorsels` retains packed runtime state across root claims. `LmdbNativeParallelKernelRows` and `LmdbNativeParallelKernelAggregate` execute IR kernels over root/page windows. `LmdbNativeExchange` supplies raw-input or independent-range work. `NativeExecutionContext` captures query ownership and distinguishes native-resource completion from captured-context settlement. `PathStep` contains `PathParallelExpansion`, which currently uses static frontier slices.

Snapshot admission and lifetime are in `core/sail/lmdb/src/main/java/org/eclipse/rdf4j/sail/lmdb/LmdbSailStore.java` and `TxnManager.java`. `TripleStore.java` commits ordinary writes under the transaction-manager write lock. The parallel snapshot family currently holds its matching read lock until the final sibling closes, whereas ordinary record operations acquire and release it per operation. Test sources mirror these package paths under `src/test/java`.

## Plan of Work


### Milestone 1: executable regressions and baseline

Run the repository's initial root quick clean install using JDK 25 and the private `.m2_repo`. Add deterministic tests to expose inability to admit a second worker group, inability to release execution capacity under backpressure, static graph-frontier work ownership, and ordinary commit exclusion by a live sibling family. Capture actual reports before production changes. Tests use latches and observable state transitions, with timeouts only as failure bounds.

### Milestone 2: shared cooperative scheduler

Add package-private `LmdbNativeWorkScheduler` in the evaluation package. It has query groups, worker leases and a bounded number of active CPU leases. A worker entering computation queues with its group. At an explicit morsel boundary it yields when a peer group is waiting. A nested-safe blocking scope releases the lease while waiting and reacquires through fair admission before computation resumes. Cancellation, interruption and group closure remove waiters and release permits exactly once.

Replace the fixed platform-thread pool with virtual worker execution, retain bounded context admission separately, and attach a scheduling group to each task reservation. Integrate all native worker families through their existing lifetime/error guards. Put checkpoints at actual work claims, and blocking scopes around bounded exchanges, startup barriers and coordination waits. Never hold a CPU lease while awaiting workers that need it. Ensure native sources close only after actual worker exit, including partial submission and context activation failure.

### Milestone 3: snapshot lifetime

Trace the pinning and retirement rules before changing `ParallelSnapshotLease`. Separate protection needed for physical map/reset operations from ordinary commit serialization. Retain physical LMDB snapshots, exact adjacency generations and the correct dictionary view for the whole family. Accept only a design whose deterministic tests show a concurrent commit completes, old siblings still see only their original data, new readers see the commit, and map resizing/closure cannot invalidate an active native cursor. Keep this work isolated from scheduling files for review.

### Milestone 4: dynamic graph-frontier work

Replace one static equal-node slice per worker with a shared per-level work domain. The level's discovered set remains immutable until all workers finish and the coordinator merges their deltas. Workers claim bounded node ranges and, where exact indexed adjacency permits, independent ranges within exceptionally large runs. Preserve context filtering, path deduplication, inverse traversal, cancellation and sequential fallbacks. Claim loops participate in the shared scheduler without scheduling the same frontier work twice.

### Milestone 5: state reuse and measurement

Inspect IR kernel setup and reset contracts to reuse root-independent worker state without retaining correlated state across roots. Measure repeated build/setup before adopting any reuse change. Do not replace semantically distinct kernel instances with shared mutable state. Add a focused comparison harness for single-query throughput, a late small query under a long query, slow consumers and graph skew. Report actual results rather than inferred speedups.

### Milestone 6: integration and publication

Run focused scheduler, lifecycle, admission, IR, packed, path and snapshot tests, then the relevant LMDB suite if the environment supports it. Check formatting and all changed-file headers. Review the integrated diff independently for deadlocks, token ownership and cleanup. Commit and push the new branch to HASMAC-AS/rdf4j, leaving main unchanged. Provide the exact commit, a comparison link, complete source access and a patch, plus actual test/benchmark evidence and remaining scope.

## Concrete Steps


The working directory is `/workspace/scratch/06fd91989bcb/rdf4j-morsels`. Set `JAVA_HOME` to `/workspace/scratch/d0a0e51b9386/toolchain/jdk-25.0.5+8` and prepend its `bin` plus `/workspace/scratch/d0a0e51b9386/toolchain/maven-mvnd-1.0.6-linux-amd64/mvn/bin` to PATH. All Maven commands use `-Dmaven.repo.local=.m2_repo`. Initial build:

    mvn -B -ntp -Dmaven.compiler.showWarnings=false -T 1C -o -Dmaven.repo.local=.m2_repo -Pquick clean install

Full build output is `maven-build.log`. Tests use `.codex/skills/mvnf/scripts/mvnf.py` where practical, or serialized manual module commands after the required install. No test command uses `-am` or `-q`. Independent agents do not run Maven concurrently in this shared checkout. Capture compact reports in `initial-evidence.txt` and retain raw logs under an ignored evidence directory. Exact selectors and observed summaries will be added when the tests exist.

## Validation and Acceptance


Under a two-CPU native budget, a second query must start useful work while the first remains incomplete. The number of actively computing native workers must never exceed the configured capacity. A worker blocked by a full bounded result queue must not prevent another group's execution. Cancellation during queued admission, at startup barriers, during blocked publication and at close must release every permit and wait for worker native cleanup.

Every frontier edge range is processed once, with the same reachability and context results as the serial reference. A fixture dominated by one hub must permit more than one worker to process its safe edge ranges. Query parity checks must assert the actual parallel route and result bag, rather than merely setting a configuration flag.

Snapshot acceptance requires actual data-changing commits and exact old/new visibility, not only synthetic lock acquisition. Existing memory ceilings, read-your-writes fallback, same-snapshot checks, term identity, query ownership and map-resize tests remain applicable.

## Idempotence and Recovery


Work only in this new branch and preserve all unrelated/untracked artifacts. Failed test runs are retained before reruns. Each production milestone can be reviewed or reverted as its own commit. No new dependencies or changes to repository permissions are required. Push only the new branch; never force-update main. If an environment limitation prevents a required check, record its exact cause and keep the final claims bounded to completed verification.

## Artifacts and Notes


Baseline: `68799c9526893999a6b97cd6bbd8477039ed4da8`. Initial full build passed. Initial admission/commit/backpressure/frontier/nested-scope/EXISTS regression evidence is preserved in `initial-evidence.txt` and `evidence/`. This file and implementation remain backed by the Git repository.

## Interfaces and Dependencies


The scheduling API is internal to the evaluation package: `LmdbNativeWorkScheduler(IntSupplier capacity)`, `newGroup()`, `enter(Group, Runnable cancellationPoll)`, static `checkpoint()` and static `blocking()`. `Group`, `Worker` and the blocking scope have explicit close semantics. Existing Java concurrency primitives and virtual threads are sufficient. No public API or external scheduling library is added.

Revision 2026-12-11: initial self-contained implementation plan after confirming current upstream/fork main and reviewing worker lifetime invariants.

Kernel reuse decision: do not rebind completed general Janino kernels. The bind contract is one-shot, generated resumable registers are not reset, interpreter hook-site lists accumulate, and aggregate work counters are cumulative. Packed workers and bound kernel producers/probes already persist across work claims. Expanding this patch into kernel reset semantics would require separate lifecycle proofs and setup-cost evidence. The paired benchmark measures scheduler effects without changing these contracts.

Revision 2026-12-11: widened the source-lifetime audit after adopting virtual workers. Added deterministic red evidence for partial submission, local cancellation while waiting for another query’s CPU lease, interrupted startup, query-counter retirement, and transaction-owned SPO cursor closure. Existing native MDB_NOTLS use permits carrier migration. General kernel rebinding and NUMA placement remain outside the implementation.

Final verification preparation: 88 targeted checks passed except the deliberately red consumed-interrupt prefix test; that bridge is now implemented. Shared native-state future waits (two cases), persistent wildcard queued startup (one case), and hub-to-empty-singleton scheduling (one case) were subsequently reproduced before their minimal fixes. All source files are frozen for the final root quick install and relevant module verify.

Follow-up observation, outside the changed behavior and not reproduced here: persistent wildcard tile close snapshots its terminal failure before joining; a late probe/source cleanup failure recorded during those joins may need separate reporting coverage. This patch retains actual-worker draining and existing reporting behavior.

Final verification, 2026-12-11 23:30Z: the mvnf workflow completed the full root quick install and selected LMDB verify successfully. Actual totals: Tests run: 1269, Failures: 0, Errors: 0, Skipped: 0. The final selection additionally covers shared native-state publication/failure identity, queued-prefix consumed interrupts, persistent wildcard queued startup, transaction cursor retirement, map growth and singleton-tail scheduling. Logs: maven-build.log and logs/mvnf/20261211-232540-verify.log.

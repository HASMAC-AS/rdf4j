# Bound LMDB reads while building adjacency

This execution plan is a living document maintained according to `.agent/PLANS.md`. The user requested an implementation in the HASMAC-AS/rdf4j fork and a benchmark against the unchanged design. The baseline is commit `96d5da70df84e9b8f5f24e481daef43f217b72be`; the implementation branch is `GH-0000-lmdb-adjacency-read-pipeline`. No issue number was supplied.

## Purpose / Big Picture

Building the compressed sparse fiber (CSF) adjacency representation currently lets every worker both read LMDB and encode pages. Several source indexes can be read concurrently near range boundaries. When storage or memory is constrained, increasing encoding workers therefore also increases competing mapped-file reads. The goal is to control reads separately while allowing several CPU workers to encode already copied data. Correctness, bounded temporary memory, cancellation, and one consistent database snapshot are requirements, not optional performance tradeoffs.

The visible result will be independently configurable read concurrency, bounded transient buffers, serialized admission of repository builds, and diagnostic counters that separate source scans from legacy-literal datatype lookups. The benchmark will compare the original baseline and changed code using identical LMDB fixtures and verify identical logical adjacency contents. Cold-cache and true memory-pressure measurements will be reported separately; limiting Java heap alone does not limit the operating system file cache.

## Progress

- [x] (2026-12-11) Pin matching fork and upstream baseline.
- [x] (2026-12-11) Create isolated implementation and baseline checkouts.
- [x] (2026-12-11) Establish build and failing regression evidence: root clean install succeeded; five focused tests produced three expected failures and no errors.
- [x] (2026-12-11) Implement bounded readers and parallel encoding, including phased parallel defaults and explicit smaller-reader profiles.
- [x] (2026-12-11) Integrate secondary reads and repository admission; first integrated run passes all 37 focused tests.
- [x] (2026-12-11) Verify ordering cancellation and memory accounting: 914 tests in 90 classes pass, with no failures, errors, or skips.
- [x] (2026-12-11) Benchmark unchanged baseline and final implementation: 36 valid samples, matching full-output digests, warm/cold and skewed fixtures. A smaller ballast control did not induce paging pressure; the failed larger allocation is excluded.
- [x] (2026-12-11) Publish the measured implementation to the HASMAC fork, verifying the complete Git tree matches the local measured candidate.
- [x] (2026-12-11) Verify and deliver the final report, all 25 changed files in full, the git patch and raw evidence. The patch applied in an isolated Git index reproduces the delivered tree; both ZIP archives pass integrity checks and all 36 final samples are included.

## Surprises & Discoveries

The current bulk builder already reads each planned statement range once; old metric names containing “pass3” do not imply three full scans. Preliminary predicate/context discovery and planning still touch LMDB. The shared atomic range counter permits a fast worker to move to the next plane while previous-plane workers are still scanning. A plane is one direction (outgoing or incoming) and one statement kind (explicit or inferred).

Page encoding is not exclusively CPU work. Legacy literal IDs can cause `ValueStore.literalDatatypeIds` to issue individual LMDB lookups while trying to prove optional uniform-datatype page metadata. Merely limiting statement scanners would leave this source of concurrent I/O uncontrolled.

The execution environment has about 9.7 GiB RAM and no mounted writable cgroup hierarchy. Available disk space is limited. Benchmarks must verify their actual cache and memory conditions, avoid machine-wide cache eviction, and identify any inability to reproduce sustained paging pressure.

Initial real-LMDB measurements exposed a significant one-reader throughput tradeoff. The 12-million-statement fixture has 24 million decoded incidences and identical canonical output hashes before and after. With eight baseline workers versus eight encoders and one reader, warm medians were about 0.303 s versus 1.448 s, and cold medians 1.293 s versus 2.649 s. Total CPU time stayed similar. The source reader's cursor traversal, decoding and grouping therefore form a serial bottleneck even though encoders overlap. These preliminary results prompted a sweep of two, four and eight same-index readers before the default was finalized. Reduced major-fault counts alone are not evidence of reduced disk bytes: these cold samples read about the same 2.575 GB.

The baseline tests reproduced cross-plane source overlap, 65 delegated datatype IDs for one repeated legacy literal, and ignored invalid read-pipeline options. Reports were archived before production edits in `logs/adjacency-pipeline/initial-surefire-reports`, with `initial-evidence.txt` and `logs/adjacency-pipeline/initial-red-tests.log`.

The known-weight range-window regression failed before correcting coalescing; its reports are in `logs/adjacency-pipeline/window-red-reports`. All six direct encoding tests and the earlier parallel/streaming suites passed at that gate. The broad suite then ran 914 tests with one diagnostic failure: reducing useful readers for a tiny default build accidentally enabled remaining encoder workers. Pipeline eligibility now follows the configured reader preference, keeping the default fused even when useful work reduces its effective reader count. The final broad rerun is recorded in `logs/adjacency-pipeline/final-adjacency-tests.log`.

Final review also found that copied input admission needed to preserve the dynamic headroom for sealing already-grown stages, not merely the minimum seal allowance. Admission now uses the same staging lock and protects minimum plus live optional seal headroom. Full-builder tests exercise 256,000 rows under a 40 MiB account and four million sparse-ID rows under a 92 MiB account. Both passed in the broad run, as did the two real-repository admission/shutdown regressions.

Normal verification is blocked by uncached Eclipse-WTP formatter artifacts; one online retry failed because Maven Central cannot resolve from this environment. Tests run with `-Dformatter.skip=true`, which skips only the formatting plugin. Changed Java sources were formatted with a cached standalone Eclipse JDT formatter and the repository settings before final validation; the final diff has no whitespace errors. Opening LMDB also warms the benchmark fixture, so cache conditioning must occur after opening the store and immediately before the timed build; the benchmark verifies residency at that boundary.

## Decision Log

Use the repository's complex-feature execution-plan routine, with focused failing behavior tests before production changes where the baseline interface permits them. This is concurrent native-memory code and requires direct lifecycle tests. Keep dependencies unchanged and Java helpers package-private unless a cross-package integration requires an internal annotated interface.

Keep the existing build snapshot family alive through every source phase. A new transaction per phase could combine different committed database versions. Source reads will be grouped by plane and the number of active readers controlled separately from encoder workers. The first prototype used one statement reader and an explicitly bounded input budget; subsequent benchmark evidence changed the final default as recorded below.

After the reader-count sweep, preserve the existing total worker allowance by default: `buildReadThreads` defaults to `buildThreads`, readers encode synchronously, and only one plane is active. With fewer requested readers, the remaining worker allowance serves the bounded encoding pipeline. This avoids making the measured one-reader CPU bottleneck the universal default. A phased eight-reader inline prototype reduced the warm regression from 4.77x to about 29%, with similar CPU work; the final implementation retains more modest source ranges within a bounded window. Final measurements on the 12M fixture found a 19.3% warm-cache regression and a 9.4% cold-cache improvement, with the same disk bytes read. Do not introduce OS-residency heuristics from unreliable proxies. Explicit one- or two-reader settings remain available for measured pressure-sensitive workloads.

The first pipeline moves owned, exact-sized primitive page inputs from a source reader to a shared encoding pool. Each admitted job reserves its copied input, conservative worker scratch, and two fixed native output slots before allocation. The owning reader drains jobs in FIFO order into the existing shard packer, retaining continuation behavior. The byte limit and per-reader share bound queued and completed output even when an early job is slow. Tiny jobs and declined optional pipeline reservations drain earlier jobs and encode synchronously. A fixed build-scoped datatype cache uses 80,224 modeled bytes and one interruptible lock; all encoding workers are joined before it closes.

Preserve exact datatype classification semantics. Add a bounded build-scoped primitive cache and serialize fallback datatype reads rather than silently dropping optional proofs. If cache scratch cannot be admitted, retain correct serialized lookup behavior with no unbounded allocation.

Use separate checkouts for baseline and candidate. Do not overwrite unrelated workspaces. Run measured builds sequentially, alternate ordering, and retain raw samples and correctness digests. Publishing to a new fork branch is within the user's request to implement using the HASMAC fork; do not merge or open an upstream pull request without a subsequent instruction.

## Context and Orientation

Production code is in `core/sail/lmdb/src/main/java/org/eclipse/rdf4j/sail/lmdb/`. `LmdbPagedCsfBaseBuilder` discovers predicates and contexts, plans ordered source ranges, sizes workspace, scans ranges, and merges immutable fragments. `LmdbAdjacencyTripleStoreScanner` reads LMDB through the pinned transactions in `LmdbAdjacencyBuildTxnFamily`. `csf/ImmutablePagedQuadCsfIndex` owns streaming page construction and continuation fragments for rows too large to fit a page. These continuations preserve order across independently constructed pieces.

`LmdbDirectAdjacencyOptions` resolves configuration and tuning properties once. `LmdbDirectAdjacencyStore.IndexOps.build` opens the pinned source family, builds a private base, and replays later changes before publication. `LmdbAdjacencyMemoryAccount` admits native and modeled Java memory before allocation. `LmdbAdjacencyMetrics` provides immutable snapshots for tests and diagnostics. New temporary buffers must participate in this accounting and be released after both success and failure.

Tests live in the matching `src/test/java` package. Existing `LmdbPagedCsfParallelBaseBuilderTest`, `LmdbPagedCsfStreamingBuildTest`, `LmdbAdjacencyBuildTxnFamilyTest`, and build interleaving/invalidation tests cover relevant behavior. Existing tests that demand cross-plane concurrency must be replaced with the new source-phase guarantee, while preserving their data and cancellation checks.

## Plan of Work

The first milestone establishes a baseline build and captures deterministic failures demonstrating mixed source planes and repeated datatype reads. Tests should use latches or explicit event traces rather than sleeps. Preserve initial test reports in `initial-evidence.txt` and detailed logs under a task evidence directory.

The second milestone changes source scheduling and page dispatch. Admit only a small set of readers for one source plane at a time. Transfer owned primitive input to encoding workers through a byte-bounded mechanism. Assign stable logical ordinals so completion order cannot change adjacency order. Retain supernode continuation metadata. A producer must stop when downstream buffers are full, and an admitted operation must have enough reserved scratch to finish without deadlocking on memory credits. Cancellation must wake every blocked producer/consumer and join workers before closing transactions or native memory.

The third milestone integrates tuning properties, counters, and build-scoped datatype lookup. Existing `buildThreads` is the total reader-plus-encoder worker allowance. `buildReadThreads` controls source readers, defaults to that allowance, and is bounded by useful worker capacity. The default keeps encoding inline; an explicit smaller reader preference enables the bounded encoding pool. `buildBufferBytes` bounds transient handoff data, with a modest default and reduction when the memory account cannot admit the requested amount. A process-wide interruptible build admission mechanism prevents multiple repositories from multiplying startup read and staging pressure. Admission precedes source snapshot pinning, and failure or cancellation always releases it.

The fourth milestone validates parity and benchmarks. Compare baseline and candidate using the same fixture and canonical digest of all emitted quads. Include mixed explicit/inferred data, selected predicates, several contexts, large fibers, failures, cancellation, tight budgets, and concurrent writers. Measurements cover a warm fixture and targeted file-cache-cold runs. Attempt a guarded memory-pressure setup only if the machine has safe headroom and the source trees exceed the remaining useful cache budget. Label unsupported or simulated conditions explicitly.

## Concrete Steps

The implementation working directory is `/workspace/scratch/8ba47f7e4594/rdf4j`; the unchanged worktree is `/workspace/scratch/8ba47f7e4594/rdf4j-baseline`. Use JDK 25 at `/workspace/scratch/d0a0e51b9386/toolchain/jdk-25.0.5+8` and Maven at `/workspace/scratch/d0a0e51b9386/toolchain/maven-mvnd-1.0.6-linux-amd64/mvn/bin/mvn`. The implementation has an independent `.m2_repo` dependency cache copied from a prior checkout.

Initial build, with `JAVA_HOME` set to that JDK:

    mvn -B -ntp -Dmaven.compiler.showWarnings=false -T 1C -o -Dmaven.repo.local=.m2_repo -Pquick clean install

Keep output in `maven-build.log`. If dependencies are absent, retry once without offline mode, then return offline. Run targeted tests through `.codex/skills/mvnf/scripts/mvnf.py` or the documented manual fallback. Never use `-am` or `-q` when running tests. Read and preserve Surefire reports. Compiler setup or dependency failures do not count as a demonstrated failing regression.

The paging benchmark sources will be `core/sail/lmdb/src/test/java/org/eclipse/rdf4j/sail/lmdb/LmdbAdjacencyPagingBuildBenchmark.java` and `scripts/benchmark-adjacency-paging.py`. Their usage, exact final commands and results are documented in `docs/benchmarks/lmdb-adjacency-build-2026-12-11.md`, with aggregate and individual-sample CSV files and compact identity metadata beside it. Use the existing `scripts/run-single-benchmark.sh` for a JMH spot check when applicable; single-build paging runs additionally need explicit cache preparation and per-process I/O counters.

## Validation and Acceptance

The new scheduling tests must demonstrate that source planes do not overlap, encoder work can remain parallel with one reader, source read concurrency stays at its configured limit, and every logical source row appears exactly once in each required direction. Output must equal the baseline including contexts and explicit/inferred classification. Tight-memory tests must show either correct bounded completion or the existing clean refusal behavior, with all temporary charges released.

Failure tests must inject source and encoder errors and interrupt blocked work, then prove every worker terminates and no charge or source transaction remains held. Repository admission must be interruptible and exception-safe. The new datatype helper must preserve values and callback failures, deduplicate successful repeated IDs, enforce bounded memory, and avoid unlimited secondary I/O.

Benchmark acceptance means reproducible commands, actual before/after timing samples, matching canonical output digests, and truthful resource conditions. A slower candidate must be investigated and improved or presented as a measured tradeoff; never infer a performance win from reduced thread count or a synthetic scheduling test.

## Idempotence and Recovery

All source edits are confined to the new task checkout. Baseline data and measured fixtures are reused read-only except for explicitly marked preparation. Never evict the machine-wide cache. Temporary pressure allocations belong to the harness and are released on every exit. Interrupted benchmark runs retain their logs and are excluded from the result summary with an explanation. Do not remove unrelated files or reset another worktree.

## Artifacts and Notes

Retain raw benchmark JSON, commands, machine details, initial and final test reports, and a concise results document. Deliver a complete changed-source archive and a git patch in addition to the fork branch. Check that every linked artifact exists and contains the expected files. Keep large generated datasets out of git.

## Interfaces and Dependencies

Use Java 25, existing LMDB bindings, existing JUnit/AssertJ tests, and existing project memory-account abstractions. Add no dependencies. Preserve existing builder overloads for tests and internal callers; delegate to a new explicit read/encoding settings path. The cross-package `PageEncodingPool` interface is marked `@InternalUseOnly`. New metrics are `BuildPipeline(readThreads, encodeThreads, bufferBytes, highWaterBytes, maximumQueuedJobs, maximumEncodeConcurrency)` and `BuildDatatypeLookups(requestedIds, cacheHits, sourceIds, sourceCalls, sourceNanos, waitNanos, modeledBytes)`. The source-ID counter counts delegated IDs, not physical disk reads.

## Outcomes & Retrospective

Implementation, validation and measurement are complete. Preliminary measurements changed the default from a one-reader pipeline to phased parallel fused construction. The final production candidate is commit `3654e96d2e9c9204e1950262a4d9ae70d8def1a5`, frozen after the successful 914-test gate. Thirty-six final samples fully decoded and matched every logical adjacency incidence. On the 12M fixture the default was 19.3% slower warm and 9.4% faster cold, with the same cold disk bytes. The optional one-reader profile used less charged build memory but was 4.15x slower warm and 1.97x slower cold. This is a measured concurrency/memory tradeoff, not a universal throughput win.

A stronger 8GiB anonymous allocation was OOM-killed before any timed JVM sample despite visible headroom; it is excluded. A 4GiB negative control completed with zero file refaults or reclaim scans/steals. The environment therefore did not demonstrate sustained paging thrash, and no such benefit is claimed. Further pressure allocation was stopped. A dedicated, visibly limited machine and a representative repository remain the performance gate for the original out-of-core objective. The Python controller now rechecks visible headroom every 64MiB and releases its mapping on exceptions; this post-measurement safety change does not alter production Java or recorded samples.

The implementation is published as `fe22947c29bffc091e9d90a4968523ddc213d904`; its entire tree exactly matches the local measured candidate. The final report and companion sample/aggregate CSV and identity metadata are committed with the branch. The patch reproduces the complete delivered tree in an isolated index. The source archive includes every changed file in full, and the verified evidence archive includes all 36 final samples, environment/process logs, frozen fingerprints and initial/final regression reports. These deliverables preserve both the successful checks and the performance limitations.

Revision note: the initial plan captured the pinned baseline and validation gates. The final revision records the experimentally chosen fused default, the successful 914-test gate, all 36 final samples, and the inability to demonstrate sustained paging pressure; it also corrects earlier prototype settings so a reader can reproduce the final implementation.

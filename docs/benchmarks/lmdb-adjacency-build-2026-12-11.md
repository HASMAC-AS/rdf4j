# LMDB adjacency build implementation and benchmark — 2026-12-11

## Conclusion

The candidate default preserves eight parallel fused readers/encoders while adding source-plane phasing and a bounded range-admission window. On this one machine and deterministic fixture, the default's median warm build was 19.3% slower and its cold build 9.4% faster than the unchanged baseline. The cold runs read essentially the entire 2.40GiB file once in both versions. These data support a measured warm-cache cost and a cold-scan improvement on this fixture, **not a demonstrated reduction in paging thrash**. The one-reader option materially reduced charged temporary build memory and major-fault counts, but was substantially slower here.

No valid experiment here established the intended out-of-core benefit. The 8GiB anonymous-ballast attempt was killed during allocation by the OS before a JVM sample started, despite the visible memory-headroom check. It is excluded. The reduced 4GiB ballast negative control completed safely, but had zero timed file refaults and zero page reclaim scans/steals; it did not create the required paging pressure. Further pressure attempts were stopped. Validation on a dedicated machine with a visible cgroup limit remains necessary.

The compact [aggregate CSV](lmdb-adjacency-build-2026-12-11.csv), [individual samples](lmdb-adjacency-build-2026-12-11-samples.csv), and [identity metadata](lmdb-adjacency-build-2026-12-11-metadata.json) are committed alongside this report. The separate evidence archive includes complete process logs, environments, test reports, and the full hash manifest.

## Timings

Every cell gives median seconds with observed minimum–maximum in parentheses. Samples per version are independent JVM processes, interleaved baseline–candidate–candidate–baseline (ABBA); two rounds for the 12M default, one round for each other case. Small sample counts and the observed spread limit statistical conclusions.

| Case | Cache | Samples/version | Baseline seconds | Candidate seconds | Candidate change |
|---|---|---:|---:|---:|---:|
| 12M mixed; default, 8 readers, fused | warm | 4 | 0.3342 (0.3232–0.3485) | 0.3988 (0.3491–0.4295) | +19.3% |
| 12M mixed; default, 8 readers, fused | cold | 4 | 1.1961 (1.1485–1.3972) | 1.0833 (1.0479–1.1551) | -9.4% |
| 1M highFanIn; default, 8 readers, fused | warm | 2 | 0.0754 (0.0543–0.0966) | 0.1105 (0.0712–0.1498) | +46.5% |
| 1M highFanIn; default, 8 readers, fused | cold | 2 | 0.2001 (0.1987–0.2016) | 0.1323 (0.1098–0.1548) | -33.9% |
| 12M mixed; default, 8, 4GiB ballast negative control | cold | 2 | 1.0774 (0.9703–1.1844) | 1.1176 (0.9454–1.2897) | +3.7% |
| 12M mixed; optional, 1 reader+7 encoders, 8MiB buffer | warm | 2 | 0.3655 (0.2993–0.4316) | 1.5177 (1.4843–1.5511) | +315.3% |
| 12M mixed; optional, 1 reader+7 encoders, 8MiB buffer | cold | 2 | 1.7475 (1.1384–2.3567) | 3.4485 (3.2374–3.6596) | +97.3% |

The optional one-reader cold baseline ranged 1.138–2.357s, so its precise relative percentage is noisy. Both candidate samples were slower than either baseline sample. No optional-pressure result is available.

## Inputs and hardware

- 12,000,000 unique statements and 24,000,000 decoded directed incidences; 10,499,968 explicit and 1,500,032 inferred statements. Sixteen predicates, four contexts, deterministic raw URI IDs; no dictionary datatype lookup workload.
- Four real LMDB indexes: spoc, ospc, posc, psoc. The 12M data.mdb file is 2,575,028,224 bytes (2,455.7MiB). Live psoc+posc pages total 997,994,496 bytes (951.8MiB); the file additionally contains other indexes and free pages.
- The 1M highFanIn fixture has 1,000,000 explicit statements, 2,000,000 decoded incidences, and a 229,761,024-byte LMDB file. Predicate 0 has one high-fan-in object; the other predicates spread edges.
- Linux/ext4 on /dev/vdb; AMD EPYC 9V74; nine allowed logical CPUs. Visible MemTotal 10,206,448KiB; no swap; no exposed cgroup mount/limit. This is a hosted environment, not a calibrated dedicated benchmark machine.
- Eclipse Temurin OpenJDK 25.0.5+8, nine visible CPUs, eight total build workers. Normal runs: -Xms128m, -Xmx768m, 2GiB adjacency budget. The 4GiB-ballast control: -Xms128m, -Xmx512m, 512MiB adjacency budget. Identical settings for baseline and candidate within each comparison.
- OS readahead enabled. Physical file layout and readahead amplification matter: a cold build reads about 2.40GiB despite the two relevant live indexes totaling about 952MiB.

## Measurement and correctness

The same benchmark class and deterministic fixture were used for baseline and candidate. One untimed build warms JIT state. A fresh measured store is opened before the cache-control handshake. Cold conditioning drops this process's owned read-only fixture mappings with benchmark-only madvise(MADV_DONTNEED), then the controller fsyncs and fadvise(DONTNEED)s that fixture only. mincore observes residency without touching pages. Every final cold sample had 0 resident fixture pages; every warm sample had all file pages resident. No global drop_caches operation was used.

Timed work is source-family creation plus adjacency construction. Fixture creation, JVM startup, store open, JIT warmup, cache conditioning, output hashing, and cleanup are outside the timer. Per-process CPU, disk read bytes, and minor/major fault deltas are captured at the build boundary. System-wide /proc/vmstat and meminfo are captured between GO and the build-finished handshake, before output validation; they are contextual evidence rather than exact per-process counters. The minimum-available-memory guard covers the entire child lifetime, including setup and validation.

Every final sample fully decoded and SHA256-hashed all logical incidences in canonical order. All versions/configurations matched within each fixture; the 12M digest is 56f4a4f068931e95c0773e3413e3a90940fa773a24059b4d1a52e62814efb6f2. Every 12M run verified a 12M statement count, 24M incidence count, source visits 24M, and complete release of charged adjacency memory after close. The 1M counts were correspondingly 1M/2M. Layout and page-count differences do not affect the canonical digest.

The default candidate reported 8 read threads, 0 separate encoder threads, 0 copied-buffer bytes, 0 queued encoding jobs. The one-reader candidate reported 1 read thread and 7 encoders, 8,388,608-byte buffer budget, 8,388,496-byte high water, up to 31 queued jobs and 7 simultaneous encoders. Its median peak charged bytes were 61,309,488 (58.5MiB), versus about 86MB (82MiB) for baseline. This metric is accounting inside the adjacency builder, not total process RSS or OS cache occupancy.

## Artifact identity

- Baseline commit: `96d5da70df84e9b8f5f24e481daef43f217b72be`.
- Measured candidate commit: `3654e96d2e9c9204e1950262a4d9ae70d8def1a5`.
- Published implementation commit with exactly the same tree: [`fe22947c29bffc091e9d90a4968523ddc213d904`](https://github.com/HASMAC-AS/rdf4j/commit/fe22947c29bffc091e9d90a4968523ddc213d904).
- Measured candidate tree: `b288bbef648f2124a118859e5ae535f919c78aec`.
- Aggregate measured source SHA256: `bd53e150341f56d5ce2068a8a437a9a8e8cee1fdb796e4c8ca8bb9e9054b6dc9`.
- Baseline compiled-class tree SHA256: `8271fd298d02a0674a6c0916f31de14ac6600fd371489f65f76c748b0833d355`.
- Candidate compiled-class tree SHA256: `41e6ecf968c93fe328fceef7ea8bd43521b765fbe031ce62b0641fd297e9998e`.
- Benchmark-class tree SHA256: `66c1cd11bd668539867da1800d10659ceb71355814c9f26ace4fd52b3a223f41`.

The final-artifact-fingerprints.json file enumerates every measured source/class/dependency hash and JDK version. Candidate production classes were copied to final-candidate-classes before measurement, so later documentation work could not alter binaries. The exact Python script used in all final runs is final-script-used.py. The post-measurement script-only safety improvement checks allocation headroom every 64MiB and closes its mapping on exceptions; it does not change timed Java code or any recorded result. Later report, execution-plan and script-only changes do not alter the measured production Java sources. The measured candidate commit above is a local evidence identifier; publication preserves its production blobs exactly.

## Raw evidence and reproduction

Each result directory contains environment.json, results.jsonl, summary.json and per-process logs with exact argv/classpath. The aggregate CSV and JSON contain final results only. Tuning data remain in separate abba-12m-* directories and tuning-summary.csv and must not be mixed with final candidate results. The failed-pressure directory contains only environment metadata; excluded-pressure-attempt.json records its invalid status.

Use the committed Java benchmark to prepare the same immutable fixture, and the Python driver to run identical baseline/candidate classpaths in ABBA order. See --help and the source documentation. A fresh output directory is required. Reproducing genuine page-cache pressure requires a machine with a trustworthy visible memory limit, not merely a small Java heap. This fixture does not measure concurrent writers, dictionary datatype misses, all skew distributions, or production restart costs outside the timed builder.


## Implemented behavior

`LmdbAdjacencyBuildCoordinator` gives repository base builds a fair, interruptible JVM-wide permit before they open their pinned transaction family. A canceled waiter does not release another build's permit. The existing snapshot family stays alive across every source phase; no phase silently opens a newer snapshot.

`LmdbPagedCsfBaseBuilder` finishes each source plane before starting the next. It retains approximately four planned ranges per reader and admits work within a moving window of twice the active reader count. A fast reader therefore cannot run arbitrarily far ahead of the oldest unfinished range. This is a logical key-range bound, not a promise about physical file offsets or OS residency.

`buildThreads` remains the total worker allowance, defaulting to one fewer than the visible processor count, with a minimum of one. The new `buildReadThreads` defaults to that allowance. The default keeps each source reader's encoding inline. An explicitly smaller reader limit assigns remaining workers to page encoding. The configured fused preference remains fused if memory, reader slots or useful source ranges reduce the actual reader count.

The optional `buildBufferBytes` ceiling defaults to 8 MiB. Owned exact-sized primitive page inputs, modeled worker scratch and two native output slots per job are admitted before allocation. FIFO draining preserves source order and supernode continuations. Queued input preserves the dynamic space needed to seal output stages already in progress. Small jobs and refused optional admission drain earlier jobs and encode synchronously. Cancellation joins workers before transactions, copied input or native output are released.

Legacy literal proofs use a fixed 4,096-entry primitive cache, bounded 512-ID deduplicated miss batches and one interruptible dictionary-admission lock. The modeled cache/scratch charge is 80,224 bytes. Complete known results are cached; unknown or short results are not. Failure to admit this optional scratch retains serialized uncached behavior. A regression fixture changed from 65 delegated ID requests for one repeated literal to one; that is a functional counter result, not an end-to-end performance measurement.

The primary implementation files are [the builder](../../core/sail/lmdb/src/main/java/org/eclipse/rdf4j/sail/lmdb/LmdbPagedCsfBaseBuilder.java), [the CSF encoder pipeline](../../core/sail/lmdb/src/main/java/org/eclipse/rdf4j/sail/lmdb/csf/ImmutablePagedQuadCsfIndex.java), [repository admission](../../core/sail/lmdb/src/main/java/org/eclipse/rdf4j/sail/lmdb/LmdbAdjacencyBuildCoordinator.java), and [datatype lookup](../../core/sail/lmdb/src/main/java/org/eclipse/rdf4j/sail/lmdb/LmdbAdjacencyDatatypeLookup.java).

For an explicitly reduced reader profile, for example two readers and at most six separate encoders within an eight-worker allowance:

```text
-Drdf4j.lmdb.directAdjacency.buildThreads=8
-Drdf4j.lmdb.directAdjacency.buildReadThreads=2
-Drdf4j.lmdb.directAdjacency.buildBufferBytes=8388608
```

These JVM properties are resolved when the store is constructed. The input allowance can be reduced by the adjacency account. The one-reader measurements above explain why a smaller reader count is an explicit tuning choice rather than the universal default.

## Validation

The final focused gate passed **914 tests in 90 classes, with zero failures, errors or skips**. It covers source ordering and plane barriers, bounded range admission, exact adjacency contents, independent encoding from one source reader, supernode continuations, source/encoder failure and interruption, tight-budget construction, snapshot coherence, concurrent publication, delta/catch-up behavior, and adjacency query consumers.

Two real-repository tests hold the first build during transaction-family admission and prove that a queued repository pins no native reader and reserves no reader slots. They also prove that shutting down a queued repository finishes before the active build is released, does not grant an extra permit, and allows a later repository to progress. Near-capacity pipeline tests build 256,000 rows under a 40 MiB account and four million sparse-ID rows under a 92 MiB account, checking bounded pipeline activity and release of all charges.

Initial failing tests and logs were retained before production changes. A separate regression exposed the old coalescer collapsing the range window into ineffectiveness. The first broad run exposed accidental queue admission for a tiny default build; that was corrected and the complete 914-test gate rerun successfully.

The root reactor completed a clean compilation/install. The exact final test selection was:

```sh
mvn -B -ntp -o -Dmaven.repo.local=.m2_repo -pl core/sail/lmdb \
  '-Dtest=Lmdb*Adjacency*Test,LmdbPagedCsf*Test,ImmutablePagedQuadCsf*Test,CompactCsf*Test,LmdbNodePredicate*Test,LmdbDirectNative*Test,LmdbCsf*Test' \
  -Dformatter.skip=true -DskipITs verify
```

The normal Spotless phase required uncached Eclipse-WTP artifacts; a single online retry could not resolve Maven Central from this environment. Changed Java files were formatted with the cached Eclipse JDT formatter and the repository's formatting settings, and `git diff --check` passed. The configured old-version binary API comparison also lacked its 6.0.0 artifact. These environment limitations do not disable the 914 executed tests. The entire LMDB test suite and remote CI are separate gates and are not claimed here.

## Running the benchmark

The committed [Java harness](../../core/sail/lmdb/src/test/java/org/eclipse/rdf4j/sail/lmdb/LmdbAdjacencyPagingBuildBenchmark.java) and [Python controller](../../scripts/benchmark-adjacency-paging.py) contain the full fixture generator and measurement protocol. Build the baseline and candidate in separate checkouts, compile the same harness against their test dependencies, and put that harness first on each classpath. `BASELINE_CP` and `CANDIDATE_CP` below contain the corresponding production classes and identical dependency versions. Full argv/classpaths from this run are retained in each process log.

```sh
java --enable-native-access=ALL-UNNAMED -Xmx768m -cp "$BASELINE_CP" \
  org.eclipse.rdf4j.sail.lmdb.LmdbAdjacencyPagingBuildBenchmark \
  prepare ./adjacency-fixture 12000000 spoc_ospc_posc_psoc mixed

python3 scripts/benchmark-adjacency-paging.py \
  --java "$JAVA_HOME/bin/java" \
  --baseline "$BASELINE_CP" --candidate "$CANDIDATE_CP" \
  --fixture ./adjacency-fixture --output ./adjacency-default-results \
  --workers 8 --cache warm,cold --rounds 2 --warmups 1 \
  --heap 768m --adjacency-budget-mib 2048
```

For the final optional pipeline comparison, use a new output directory, `--candidate-readers 1 --candidate-buffer-mib 8 --rounds 1`. For the smaller skewed fixture, prepare a different directory with `1000000` and `highFanIn`.

The evidence supports review of the concurrency controls and their measured tradeoffs. It does not support a universal throughput improvement or a claim that sustained page-cache thrashing was reduced. The remaining performance gate is a representative repository under a trustworthy memory limit that actually produces file-page refaults.

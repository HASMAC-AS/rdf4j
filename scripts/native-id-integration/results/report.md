# RDF4J native execution IDs: implementation and measured results

Integration snapshot: 14 December 2026. Upstream main base: `bbf6e0847c0c2cf3dc9deb718a0031aecf7776f4`. Local branch: `GH-0000-native-execution-ids`.

## Outcome

The shared-coordinate prototype is now integrated into actual LMDB native query execution. Required independent-star counts can use it through both the IR projection boundary and the automatically selected factorized aggregate strategy. Repeated fixed-predicate paths use it through interpreted kernels, generated row and aggregate kernels, and the existing path-count machinery.

The strongest complete-query results are star counts: the final automatic-dispatch campaign measures about 1.8–2.0× speedups for four of the five tested star shapes. The eight-predicate shape improves more modestly. A count over 32 distinct path starts improves from 14.59 ms to 11.00 ms when warm, with about 68% less evaluation-thread allocation. Endpoint-producing SELECT timing is inconclusive; its allocation falls about 7.5%. First-invocation path COUNT latency worsens and remains an explicit tradeoff.

The implementation is opt-in. It preserves canonical 64-bit RDF term IDs and the persistent store format. Its new IDs are coordinates owned by one execution domain, with exact conversion at the boundaries. It does not establish a reason to enable this globally for all workloads yet.

The final candidate passed **212 selected tests with zero failures, errors or skips**, including 17 end-to-end methods. All four production modules changed since the verified dependency runtime were rebuilt from complete current source. This was direct Java compilation and JUnit Platform execution; an incomplete Maven plugin/dependency cache prevented a full Maven reactor/Surefire gate. The distinction is material and is retained throughout this report.

## Enable and apply

With the existing LMDB native engine and appropriate adjacency configuration enabled, set:

```text
-Drdf4j.lmdb.nativeDenseIds.enabled=true
-Drdf4j.lmdb.nativeDenseIds.maxBytes=33554432
```

The enable flag defaults to false. The byte cap defaults to 32 MiB. This cap applies to one path state across its admitted context entries, or one star build. The existing shared query ledger also limits aggregate memory across all states, workers and operators. Optional dense admission does not force spilling or reclamation elsewhere.

The downloadable patch is against the exact upstream base above. In an isolated checkout of that base:

```bash
git apply --check /path/to/rdf4j-native-execution-ids.patch
git apply /path/to/rdf4j-native-execution-ids.patch
```

The source ZIP contains the **complete contents of every changed or new file**, with repository-relative paths. It is an overlay for the stated base, not an entire RDF4J distribution. It includes the production implementation, five new test files, validation and benchmark helpers, design notes, and the living execution plan. No POM or production dependency changes are needed.

## What information the execution ID carries

A canonical term ID identifies an RDF term. A local execution ID additionally identifies that term's position in an exact relation domain. That position can address a CSR row, a presence bit, a count column and a visited bit without a separate canonical-ID lookup at every step.

The full logical handle is **domain owner plus integer coordinate**. Source identity, term authority, snapshot validation, predicate, direction, context restrictions and lifetime live in the owner. Repeating those fields in every edge would discard the memory advantage. The containing state supplies them, and integers from separate owners are never assumed interchangeable.

This separates three proofs that must remain distinct. A bijection proves canonical identity. The graph view proves which edges are visible. The operator's producer domain proves which starting rows it is allowed to count. Arithmetic structure alone proves none of the latter two. Local integer order is an execution detail and does not implement SPARQL numeric comparison, lexical ordering or term equality.

| Structure | Coordinate use | Canonical boundary |
| --- | --- | --- |
| Path domain | Maps canonical values to nonnegative int codes | Exact inverse restores every original 64-bit value |
| Detached path CSR | Int neighbors address rows and reusable traversal state | Starting bindings enter through the domain; outputs leave through it |
| Star coordinate grid | Aligned predicate-presence words and degree columns | Exact root-key checks and presence bits establish membership |
| Sparse degree column | Rank of a presence bit addresses compact counts | No lossy approximation or binary search over canonical keys |

This architecture preserves the earlier prototype's useful result: shared addressing matters more than adding descriptive bits to an otherwise opaque ID. It also admits conversion only where the engine has enough work to use it. Durable type tags, global renumbering, and a persistent shared-domain cache are outside this integration.

## Path integration and admission

`KernelDenseIdDomain` constructs an exact unsigned-sorted unique domain. It recognizes a complete arithmetic progression only after proving every member and every gap. Such a domain can encode canonical values with base, stride and cardinality. Irregular IDs retain an exact primitive hash mapping. Local code zero is valid; an absent code uses a separate sentinel. Arithmetic coding does not merge lexical aliases such as two distinct literal labels representing the same numeric value.

`KernelDensePathState` builds detached CSR arrays with int neighbors. Both roots and neighbor-only endpoints belong to the domain. Context filtering happens during construction. Duplicate physical edges can remain: visited-state semantics still emit each reachable endpoint once per incoming solution mapping. Duplicate incoming mappings retain their SPARQL bag multiplicity.

The first traversals continue on the canonical representation. Only normally completed traversals contribute admission evidence. Conversion requires at least two completed traversals and accumulated canonical work of at least:

```text
max(2048, 4 * (complete relation key count + complete relation quad count))
```

This is an initial conservative heuristic, not a guarantee about future work. It avoids paying conversion for a single traversal or for a tiny reachable component in a much larger relation. In the measured 32-start path cases, one build served 27 dense traversals. Early close and cancellation do not artificially raise the work estimate. For `p*`, the already-legal identity row is emitted before promotion, preserving short-circuiting such as `LIMIT 1`.

The workspace uses a visited bitmap, an int DFS stack and a touched-word list. Reuse clears only touched bitmap words. Each activation leases mutable workspace exclusively; reentrant use falls back while it is busy. Positive-length `p+` returns its start only when an accepted cycle actually reaches it.

`NativeExecutionContext.nativeState` owns the state. Its identity includes source, term authority, worker thread, private planner attempt, predicate and direction. At most four exact context selections reside in one state. A stable graph-view validator is required and checked on bind, construction, reuse and traversal. A reusable compiled plan does not retain graph state from an earlier evaluation. Borrowed adjacency is consumed only within its owning activation.

`KernelContext` uses fixed last-adjacency/state fields. The integration does not allocate an adjacency-count-sized cache before optional memory admission, and non-path operators do not construct path state. Switching path sites preserves each domain's identity and ownership.

Full construction peak and traversal workspace are reserved before graph arrays are allocated. Retained memory remains charged until the final active lease closes, even if the owning context closes first. Conversion and traversal poll cancellation and planner deadlines. Real cleanup failures remain observable even when cancellation uses a stackless, suppression-disabled private exception.

## Star integration and automatic strategy selection

`LmdbNativeDenseStar` supports exact global counts over required independent stars. The admitted shape has 4–32 fixed-predicate patterns, one unbound shared subject and a fresh object variable per leaf. Every predicate needs at least 512 physical roots. Filters, ranges, bound leaves, shared leaves, root aliases, incoming bindings to produced variables, variable predicates and variable graph outputs retain the existing implementation. Context restrictions must agree and have an accepted exact scope.

For each predicate, the helper reads root metadata and exact matching quad multiplicity. It does not build unused object-neighbor arrays or materialize RDF Values. This is essential for correctness: an unrestricted leaf can have several matching copies of the same SPO in different contexts. Multiplying Boolean membership would undercount those copies.

Positive ascending roots define a shared affine grid using the common low-bit shift. Holes remain explicit in predicate-presence bitmaps. Excessively wide or sparse grids decline: every code is less than `2^24` (at most `2^24` coordinates), with span below four times the sum of physical root counts. A predicate with at least one-quarter occupancy gets a dense count column. Sparser columns keep compact counts and map a present coordinate to its row using a per-word prefix plus population count. Prefixes use unsigned shorts through 65,535 roots, and ints above that.

Presence words from **all** required leaves are intersected before any degree product. A root missing a late predicate therefore cannot overflow an intermediate product that would never contribute a result. Products and total counts retain the existing checked factorized arithmetic behavior. The scalar projected cursor supports both weighted consumption and ordinary repeated-row iteration.

The helper is connected to `MultiJoinPlan.openProjected` and its shared projection boundary. The shared adapter accepts one empty exact-weight channel. Presence-only or mixed requests decline before computing an unobserved bag product, preserving existing DISTINCT and overflow behavior.

An important measurement-driven iteration was needed for automatic execution. The original integration engaged through forced IR, but the tested automatic star queries selected `factorizedTail`, which bypassed that boundary. A narrow private adapter in `NativeGroupIteration.evaluateFactorizedInternal` now calls the same count helper after that strategy has been selected. It accepts no group keys and only equivalent non-DISTINCT `COUNT(*)` specifications. Aliases, HAVING's copied aggregate and the one zero-valued scalar row for an empty intersection are preserved. Mixed, grouped and DISTINCT aggregates retain their existing producers. The dispatcher proposal, quote and enclosing tail lifecycle stay in charge; successful execution records `prefix=denseCoordinates`.

## Complete relation versus producer window

`NativeAdjacency.completeRelationForExecution()` is an explicit borrowed capability. Its default is unavailable. Complete direct and decoded views return themselves. Worker key/page windows can expose their complete underlying relation.

The two operators intentionally use that capability differently. Reachability must be able to leave the worker's initial key window, so a path can convert the complete underlying graph. A root count must preserve the worker's producer domain, so a star declines if the borrowed view's complete relation is a different view. Tests exposed and fixed an early implementation that widened a restricted star window. Merely supporting key enumeration is not a completeness proof.

## Final complete-query measurements

The headline campaign is `benchmark-default-route-final`, tied to candidate source fingerprint `0bfb6701f53b4d07a2cd3e574084631ff79237a74007c4a4ae4a6792eaeaf810` and upstream fingerprint `70cdea44b4c4581e12bdfc5b40fe8689acb6bd6e09877137bed5e1865b6b2a2a`. It contains 81 sequential JVMs: nine cases, three variants and three balanced forks. Each JVM used 3 seconds warmup and five sample windows of at least 500 ms. Each table entry is the median of the three per-fork sample medians. Ratios are reference time divided by enabled time; above one means faster.

All variants use serial native execution, interpreter and Janino enabled, synchronous Janino compilation, direct adjacency `PREFER`, and the same immutable store files. The harness prepares a fresh query on every invocation, then evaluates, consumes all results, converts SELECT endpoint Values to strings, and closes the result. Conversion into the dense representation is inside query timing. Fixture loading, store opening and adjacency hydration finish before timing.

| Workload | Main ms | Candidate disabled ms | Candidate enabled ms | Main / enabled |
| --- | ---: | ---: | ---: | ---: |
| Full star, 4 predicates | 10.045 | 9.847 | 5.005 | 2.007× |
| Full star, 8 predicates | 70.910 | 70.560 | 61.743 | 1.148× |
| Full star, 16 predicates | 41.014 | 42.711 | 21.810 | 1.881× |
| Selective star, 16 predicates | 46.774 | 43.957 | 24.007 | 1.948× |
| Sparse-column star, 16 predicates | 51.439 | 50.383 | 28.382 | 1.812× |
| Path COUNT, 32 distinct starts | 14.590 | 16.635 | 11.004 | 1.326× |
| Path SELECT, 32 mixed/repeated starts | 95.159 | 99.540 | 87.395 | 1.089× |
| Path COUNT, 32 identical starts (control) | 11.136 | 13.904 | 9.287 | 1.199× |
| One reachable edge beside a large relation (control) | 0.838 | 1.022 | 1.151 | 0.728× |

The last two rows are non-engagement controls. Their numerical ratios are retained for completeness and must not be described as dense-ID speedups. The original tiny-query control prompted the targeted recheck below.

The four-predicate full star, sixteen-predicate full star, selective star and sparse-column star show substantial complete-query gains relative to the upstream native-engine baseline. The enabled fork ranges are separate from both controls for all five star fixtures. The distinct-start path COUNT also has separate enabled and baseline ranges. These are useful experimental results, not formal confidence intervals or guarantees for real data.

The mixed-start SELECT emits 130,575 materialized endpoint rows. Its fork ranges overlap. Against candidate-disabled, its three same-fork ratios are approximately 1.139, 0.994 and 0.967. Its median suggests improvement, but the distribution does not establish a repeatable throughput gain. The allocation reduction is the clearer finding.

The identical-start COUNT already uses the existing aggregate-state memo and never engages dense traversal. Its apparent timing improvement is a control variation, not evidence for this implementation. The eight-predicate star takes more total time than the sixteen-predicate fixture; these are complete-engine measurements with planning, selection and allocation costs, not monotone timings of one isolated bitmap loop. No unprofiled cause is asserted.

### Fork distributions

Ranges are the minimum and maximum of the three fork medians, in milliseconds. They are not minimum/maximum individual invocations or confidence intervals.

| Workload | Main range | Disabled range | Enabled range |
| --- | ---: | ---: | ---: |
| Full star, 4 predicates | 8.023–10.663 | 8.332–11.947 | 4.184–5.415 |
| Full star, 8 predicates | 67.683–76.595 | 68.159–84.290 | 55.190–64.323 |
| Full star, 16 predicates | 37.633–42.408 | 41.857–44.051 | 18.943–24.403 |
| Selective star, 16 predicates | 43.030–48.946 | 42.529–44.339 | 23.124–24.107 |
| Sparse-column star, 16 predicates | 51.186–55.410 | 46.966–52.902 | 25.671–29.991 |
| Path COUNT, 32 distinct starts | 14.165–22.335 | 14.630–17.516 | 10.702–12.286 |
| Path SELECT, 32 mixed/repeated starts | 78.775–127.847 | 77.189–102.687 | 79.802–103.278 |
| Path COUNT, 32 identical starts (control) | 9.834–14.836 | 10.423–14.468 | 7.975–15.694 |
| One reachable edge beside a large relation (control) | 0.784–0.887 | 0.743–1.845 | 0.807–1.433 |

### Allocation

Values below are MiB allocated on the evaluation thread per complete query, including harness result consumption. They are not process RSS, native memory, total allocation on helper threads, or dense-state footprint. The ledger metrics are separate reservation estimates.

| Workload | Main MiB | Disabled MiB | Enabled MiB | Reduction versus main |
| --- | ---: | ---: | ---: | ---: |
| Full star, 4 predicates | 3.911 | 3.912 | 0.977 | 75.02% |
| Full star, 8 predicates | 99.872 | 99.884 | 92.989 | 6.89% |
| Full star, 16 predicates | 50.519 | 50.518 | 32.304 | 36.06% |
| Selective star, 16 predicates | 47.737 | 47.739 | 36.760 | 22.99% |
| Sparse-column star, 16 predicates | 55.611 | 59.876 | 44.790 | 19.46% |
| Path COUNT, 32 distinct starts | 4.405 | 4.410 | 1.411 | 67.98% |
| Path SELECT, 32 mixed/repeated starts | 39.856 | 39.857 | 36.859 | 7.52% |
| Path COUNT, 32 identical starts (control) | 1.345 | 1.348 | 1.349 | -0.29% |
| One reachable edge beside a large relation (control) | 0.134 | 0.134 | 0.134 | -0.08% |

The four-predicate star allocates about 75% less, the full sixteen-predicate star about 36% less, and the distinct-start path COUNT about 68% less. The endpoint-producing SELECT reduction is about 7.5%. These totals include planning and final result work, so they should not be equated with an internal edge-array compression ratio.

### First invocation after store readiness

Each fresh JVM separately records its first complete query before warmup. The table shows the median of three such invocations. The physical store and adjacency are already ready, so this includes query/JIT/code-generation cold costs but does **not** measure cold-disk startup or database load.

| Workload | Main first ms | Disabled first ms | Enabled first ms |
| --- | ---: | ---: | ---: |
| Full star, 4 predicates | 674.718 | 655.035 | 611.863 |
| Full star, 8 predicates | 1083.156 | 1125.156 | 735.095 |
| Full star, 16 predicates | 1246.027 | 1222.366 | 750.815 |
| Selective star, 16 predicates | 1454.525 | 919.505 | 718.008 |
| Sparse-column star, 16 predicates | 930.924 | 990.038 | 676.258 |
| Path COUNT, 32 distinct starts | 746.340 | 710.135 | 1163.487 |
| Path SELECT, 32 mixed/repeated starts | 1161.127 | 1300.405 | 1161.932 |
| Path COUNT, 32 identical starts (control) | 708.609 | 646.700 | 1002.963 |
| One reachable edge beside a large relation (control) | 572.700 | 497.770 | 453.487 |

The distinct-start path COUNT is the material negative result: enabled first-invocation latency is about 1.163 s versus 0.746 s on main and 0.710 s with the candidate disabled. The warm gain therefore does not justify a claim of improved first-query latency. The cold measurement includes several costs together; it does not isolate how much belongs to conversion versus class loading or JIT.

### Longer-warmup tiny-query control

The initial campaign showed the tiny query slower with the candidate, even though it chose `nestedLoop` and never engaged dense IDs. To investigate that concrete risk, one additional campaign repeated **only this case**, using the exact same production classes, byte-identical harness, physical store and JVM flags. It used three balanced forks, 10 seconds warmup and five sample windows of at least 1 second. Both campaigns are preserved; the recheck does not replace or erase the original result.

| Tiny-query campaign | Main median ms (fork range) | Disabled median ms (fork range) | Enabled median ms (fork range) |
| --- | ---: | ---: | ---: |
| Original: 3 s / 500 ms | 0.838 (0.784–0.887) | 1.022 (0.743–1.845) | 1.151 (0.807–1.433) |
| Recheck: 10 s / 1 s | 0.309 (0.269–0.311) | 0.266 (0.233–0.379) | 0.261 (0.251–0.270) |

The original slowdown did not reproduce: the longer-warmup medians are 0.309 ms on main, 0.266 ms with the integration disabled and 0.261 ms enabled. The corresponding fork ranges are 0.269–0.311, 0.233–0.379 and 0.251–0.270 ms. All nine recheck executions still use `nestedLoop` and report no dense engagement. Median evaluation-thread allocation is effectively equal at 135.672, 135.731 and 135.677 KB respectively.

This resolves the immediate evidence of a repeatable tiny-control regression, but it does not prove zero overhead across workloads. The large change from the shorter-warmup campaign shows that this query is sensitive to warmup/runtime variation. Its apparent recheck improvement cannot be credited to dense IDs because the representation never engages. Both campaigns remain in the raw evidence and CSV; no extra control or broad benchmark sweep was run after this targeted recheck.

### Fixtures and correctness during timing

The full-star fixtures contain 4,096 subjects and two matching objects per predicate. The selective sixteen-predicate fixture has 8,192 possible subjects, approximately 75% presence per column plus a shared guaranteed intersection. Its columns are mostly dense. The sparse-column fixture instead has exactly one 1/8-density predicate (1,024 roots among 8,192 coordinates), with the other fifteen predicates present throughout. That case reports a bitmap-rank column and is the actual sparse-column test. It proves that rank is exercised while the combined implementation improves the complete query; it does not isolate rank's contribution or establish the one-quarter density threshold as optimal.

The long path fixture has 4,096 vertices and 4,095 chain edges. The distinct-start COUNT uses 32 different starting vertices. Mixed-start SELECT uses the first start twice and the following thirty starts once each. Identical-start COUNT repeats one start 32 times. The tiny control has one isolated reachable edge alongside a 65,536-vertex chain on the same predicate.

Every measured invocation checks its closed-form row count and aggregate or commutative checksum. SELECT consumes every authoritative endpoint string. Exact binding-bag parity with the generic engine is checked separately in JUnit; the checksum is a benchmark-validity guard, not a substitute for those semantic tests.

| Case key | Returned rows | Aggregate value, when applicable |
| --- | ---: | ---: |
| `star-full-4` | 1 | 65,536 |
| `star-full-8` | 1 | 1,048,576 |
| `star-full-16` | 1 | 268,435,456 |
| `star-selective-16` | 1 | 22,216,704 |
| `star-sparse-16` | 1 | 67,108,864 |
| `chain-distinct-count` | 1 | 130,544 |
| `chain-repeated` | 130,575 | — |
| `chain-same-count` | 1 | 131,040 |
| `path-tiny` | 1 | — |

## Runtime observability

The benchmark captures explanations after timing, avoiding telemetry prewarming of the first query. Explanations document the observed route for the configured query; they do not instrument every timed invocation. Shared metrics mirrored onto several plan nodes are read with maximum, not summed.

| Metric | Meaning |
| --- | --- |
| `nativeDensePathBuildsActual` | Completed converted path graphs |
| `nativeDensePathTraversalsActual` | Activations using a converted graph |
| `nativeDensePathRetainedBytesActual` | Conservative retained-byte estimates recorded at builds |
| `nativeDensePathDeclinesActual` | Admission attempts declined after eligibility evidence |
| `nativeDenseStarCountsActual` | Completed dense star projections |
| `nativeDenseStarRootRowsActual` | Physical root metadata rows examined in completed nonempty builds |
| `nativeDenseStarCoordinatesActual` | Coordinate-grid sizes in completed nonempty builds |
| `nativeDenseStarRankColumnsActual` | Columns using bitmap rank |
| `nativeDenseStarBuildBytesActual` | Conservative peak claims recorded at completed nonempty builds |

These are cumulative counters or footprint estimates, not live-heap/RSS measurements. The measured path cases record one build, 27 dense traversals and 181,576 retained bytes. The full four-, eight- and sixteen-predicate stars record peak claims of 400,256, 796,416 and 1,588,736 bytes. The sparse-column star records 2,989,824 bytes, 8,192 coordinates and one rank column. All remain under the 32 MiB optional cap.

## Correctness, failure-driven iterations, and review

The final gate includes the five new test files plus the existing kernel-lowering, kernel-memory and expansion-cancellation tests. Its retained JUnit XML reports:

```xml
<testsuite name="JUnit Jupiter" tests="212" skipped="0" failures="0" errors="0" />
```

The original baseline run had 156 tests: 154 passed and two failed only at missing dense-engagement metrics. Their exact query results already passed. This establishes a real native integration target rather than using a missing class or compilation error as the behavioral red test.

| Retained execution | Observed result | Contract established or fixed |
| --- | --- | --- |
| `20261214T212703.119234Z-baseline-red` | 156 tests; two missing-engagement failures | Real path and star queries must reach the new representation |
| `20261214T213536.071135Z-expanded-baseline` | Ten E2E methods; eight pass, original two fail | Broader semantic expectations already hold on main |
| `20261214T214411.438589Z-first-candidate-frozen-inputs` | 40 tests; 35 pass, four assertion failures, one unsupported fixture error | Generated resumable path wiring and cleanup failures needed fixes; unsupported parallel fixture replaced by a baseline-admitted query |
| `20261214T214454.992109Z-star-replay-red` | Expected 512 ordinary rows, observed one | Scalar weighted cursor must also preserve ordinary bag replay |
| `20261214T214555.238073Z-star-window-red` | Restricted producer window incorrectly accepted | Star count cannot widen its producer domain |
| `20261214T220030.740531Z-default-star-route-red` | Four exact-result tests fail only at missing engagement | Automatic factorized COUNT route must use the shared helper |
| `20261214T220333.488378Z-default-route-candidate-gate` | 212 pass; zero failures/errors/skips | Exact final source gate |

Coverage includes generated and interpreted engagement; parallel worker result bags; duplicate and UNDEF input mappings; lexical literal, blank-node and triple endpoints; zero-length identity and cycles; graph-copy multiplicity; explicit/inferred separation; old readers after writer commit; key/page-window reachability; unknown/partial view refusal; tiny budgets; early close; cancellation; release failures; reentrant workspace ownership; switching domains; sparse rank boundaries; absent roots; empty global counts; aliases/HAVING; and mixed/DISTINCT/grouped aggregate fallback.

Several tempting shortcuts were rejected during review. A key-enumerable window is not a complete relation. An arithmetic domain is not a graph-membership proof. Boolean star leaves lose quad multiplicity. Optional state must not allocate proportional caches before admission. A timeout must not hide a real close failure. A one-fork selective timing outlier was not sufficient evidence to add a new overlap-sampling heuristic.

## Build and experiment provenance

The normal Maven route was attempted but could not complete with the available plugin/dependency cache. The fallback starts with a SHA-256-verified upstream CI runtime JAR and physically removes old classes in every rebuilt module namespace. It then compiles every current Java source in `core/queryalgebra/model`, `core/queryalgebra/evaluation`, `core/rio/turtle` and `core/sail/lmdb`, in dependency order. Unchanged GeoSPARQL remains a separate dependency. Module POMs and dependency versions did not change between the runtime base and integration base; the root POM changed quick-profile archive options.

The final candidate compiled 1,310 source files into 4,312 classes. The baseline compiled 1,307 into 4,299. Frozen receipts hash all runtime inputs and compiled classes. Tests compile from copied source snapshots against the declared JUnit 6.1.3 and Mockito 5.24.0 artifacts with verified hashes. Source integrity is checked before historical runs. Earlier incomplete setup attempts and integrity-invalidated runs are not used as behavioral evidence.

The verified dependency runtime is from upstream revision `7d99941763c310a835844b7217dfab7a82296d3b`, CI workflow 49206509703, artifact 16715226886. Runtime JAR SHA-256 is `2bafb5fb0e4633068bd2d8498f9f73edd55e72d9ba60ad775be1059aac7fe5e1`. The downloaded archive SHA-256 is `649e0ea9c8e817b0803c35cc0d8836ab04aa1475a35cf6624bbe3f909d34f1f9`. Dependency provenance and retrieval scripts are retained; the large third-party runtime and JDK are not duplicated in the deliverable archives.

Measurements used Temurin 25.0.5+8 on Linux x86_64, glibc 2.41 and kernel 6.18.64, with:

```text
-ea -Xms1g -Xmx1g -XX:ActiveProcessorCount=4 --enable-native-access=ALL-UNNAMED
rdf4j.lmdb.parallel.enabled=false
rdf4j.lmdb.janinoCodegen.synchronous=true
```

Native evaluation, the kernel interpreter and Janino were enabled for all variants. Thus automatic means existing strategy selection within that explicit common configuration, not every factory default. Stores use `spoc,posc,ospc`, direct adjacency `PREFER`, and `forceSync=false`; writes complete outside timing. Every timed process asserts it did not load its fixture. One JVM runs at a time, with no simultaneous compilation, tests or packaging work during final measurement.

The campaign rotates variants across forks and randomizes case order deterministically. There are three forks per cell, which limits confidence. Serial query measurements do not establish parallel throughput. Parallel correctness is tested separately. The final 81-JVM campaign and nine-JVM control recheck contribute 450 warm sample windows and 90 first-invocation records to the measurements CSV. It preserves actual invocation counts and nanosecond/allocation values. The evidence ZIP retains per-JVM commands, raw logs, parsed records, summary JSON/CSV, source and dependency receipts, source snapshots and JUnit reports.

A prior 27-JVM generated-IR campaign belongs to the earlier cache-refined source `2cbf52ec013164ac5a99b82e78ea8f4b316b78bd44920d228b19c33133eadd63`. It motivated the automatic-dispatch integration and is retained as development evidence. Its results are not pooled with the final source. Pilot and older standalone kernel numbers likewise do not become complete-query claims here.

## Remaining limits and engineering judgment

The current evidence supports keeping the execution-domain architecture and the narrow star integration. It also supports reusable int/bitmap path state for repeated expensive traversals. It does not support a blanket claim that smaller IDs improve every query, or that the feature is ready to become the unconditional default.

The clearest remaining performance costs are first-invocation path COUNT overhead, whose causes were not isolated, inconclusive endpoint-producing SELECT timing, and variation in tiny non-engaging controls. Admission uses observed work and bounded memory, but future-work estimation remains heuristic. The per-state cap does not eliminate the need for the shared query budget. Irregular canonical domains retain hash translation, and wide star grids decline. No cross-query converted-graph cache is introduced, because persistence across snapshots would require a separate invalidation and lifetime design.

Semantic scope is deliberately narrower than all native algebra: bound/shared star leaves, variable graphs, grouped or mixed aggregate shapes, unknown relation metadata and unavailable completeness proofs keep their existing routes. This preserves exact behavior while leaving identifiable extension points. Real production datasets, mixed read/write load, broad distribution of query sizes, cold-disk conditions and parallel throughput have not been established by these fixtures. A normal Maven/module CI run remains required before a merge decision.

## Reproduction and file map

`scripts/native-id-integration/README.md` contains the exact build/test/benchmark commands, including normal Maven and the auditable source-compilation fallback. `DESIGN.md` documents the new internal contracts, ownership, gates and telemetry. The source overlay contains complete modified/new Java files and helpers. The patch includes only intended repository files. The evidence bundle keeps valid historical red tests and the exact final green/timing receipts.

| File | Contents |
| --- | --- |
| `rdf4j-native-execution-ids-source.zip` | Complete changed/new files against the stated upstream base, plus report and measurements |
| `rdf4j-native-execution-ids.patch` | Applyable Git diff for the integration and reproducibility files |
| `rdf4j-native-execution-ids-evidence.zip` | Frozen manifests, production/test source snapshots, JUnit evidence, raw timing records and verification details |
| `rdf4j-native-execution-ids-report.md` | This report |
| `rdf4j-native-execution-ids-measurements.csv` | 540 first-invocation/warm-window records from the final campaigns |
| `rdf4j-native-execution-ids-artifacts.json` | Artifact sizes/hashes and package verification |
| `rdf4j-native-execution-ids-SHA256SUMS.txt` | Checksums for the deliverables |

The patch is verified by applying it to pristine base files and comparing complete resulting bytes with the intended source overlay. ZIP members and CRCs are checked. The manifests identify the actual source fingerprints and do not imply a full Maven or complete RDF4J suite pass.

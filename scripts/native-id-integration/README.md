# Native dense ID integration: reproducible validation and query experiments

This directory tests the query execution prototype against upstream RDF4J main. The original
[report](results/report.md) and [measurements](results/measurements.csv) are for the imported
prototype, not for later commits on this experiment branch. It does not change the durable LMDB value ID format. The benchmark executes complete SPARQL queries through `SailRepository`, including native dispatch, admission, query-local representation construction, execution, result conversion, consumption and close.

The [follow-up results](results/follow-up.md) compare the newer branch checkpoints and include the Maven gate,
the warm-sample data, and the hashes of the classes actually loaded during timing.

## What is measured

The three comparison variants are:

| Variant | Production classes | `rdf4j.lmdb.nativeDenseIds.enabled` | Purpose |
| --- | --- | --- | --- |
| `baseline-off` | Frozen upstream main | `false` | Unmodified reference |
| `candidate-off` | Frozen modified main | `false` | Cost of adding the integration while disabled |
| `candidate-on` | The same modified classes | `true` | Benefit and cost of the new representations |

`automatic` leaves native strategy selection to the existing dispatcher. `interpreted` and `generated` request the existing strict IR strategy names. Bare path row queries (`chain-single`, `path-tiny`, `path-all-pairs`) have no operator fusion opportunity and cannot use those forced strategies in the baseline. Their unsupported forced cells are listed in `unsupported-cells.json`; their ordinary automatic execution remains part of the comparison. The harness does not add extra joins to make them eligible.

All three variants use the same serial configuration: `rdf4j.lmdb.parallel.enabled=false`, native evaluation enabled, the kernel interpreter enabled, Janino enabled, and `rdf4j.lmdb.janinoCodegen.synchronous=true`. Thus `automatic` describes strategy selection within this explicit configuration, not every factory default. Synchronous code generation avoids an asynchronous compilation transition during the experiment. The store uses `spoc,posc,ospc`, direct adjacency `PREFER`, and `forceSync=false`; fixture writes finish outside timing.

The measured session used Temurin JDK **25.0.5+8**, `-ea -Xms1g -Xmx1g -XX:ActiveProcessorCount=4 --enable-native-access=ALL-UNNAMED`, one JVM at a time. The final comparison uses three balanced forks, 3,000 ms warmup and five samples of at least 500 ms per JVM. Sample records also report actual invocation counts, since a long query can exceed the requested interval. These are serial measurements; the separate JUnit gate exercises parallel worker correctness.

The fixtures include full and selective independent stars with 4, 8 and 16 predicates; a long chain with one start or repeated starts; one isolated reachable edge alongside a much larger relation; and all-pairs reachability. Both SELECT and COUNT path fixtures are available. Repeated COUNT has separate distinct-start and identical-start cases, since the existing canonical count memo can already answer the latter efficiently. One-byte dense budgets exercise admission refusal. All fixtures use one explicit active graph.

`star-selective-*` has approximately 75% presence per predicate plus a shared guaranteed intersection. It tests selective overlap but mostly dense degree columns. The separate `star-sparse-16` case has exactly one 1/8-density predicate: 1,024 roots among 8,192 total coordinates, with the other fifteen predicates present throughout. That case exercises sparse degree/rank lookup and is not interchangeable with the 75% selective case.

`star-mixed-4` alternates 4,096 IRI and 4,096 blank-node subjects. Each subject matches all four predicates with degree two, so `COUNT(*)` must return 131,072. Mixing term kinds makes a low-bit shift alone insufficient to compact this domain. This follow-up control was not part of the original timing campaign.

For SELECT, every row is consumed and every projected endpoint is converted to its authoritative string value. A closed-form row count and commutative checksum are checked on every invocation. Aggregate queries check the exact closed-form result. These checks protect benchmark validity; the integration's JUnit tests separately compare complete binding bags and exercise RDF identity, contexts, nullable inputs, snapshots, inference, cancellation and memory ownership.

Each fresh JVM records its first preparation, first complete evaluation and their sum separately. Warm samples report complete evaluation time, preparation and execution phases, evaluation-thread allocation and process GC counts. `prepare_each` parses/prepares the query for every invocation; `reuse_prepared` reuses the prepared `TupleQuery` but executes and closes a fresh result every time. Query text is constructed before timing. Dense construction and conversion remain inside evaluation timing.

RDF4J performs optimization and native lowering during evaluation as well. Consequently, `prepare_ns` measures the public preparation call and strategy setup, not every planning cost; `evaluate_ns` includes the engine's remaining planning, admission, execution, conversion and close work. The harness is a complete-query comparison, not a phase-isolating profiler.

The store fixture is created and direct adjacency is made ready before timing. The same immutable physical store is then reopened across variants and forks. Fixture loading, store initialization and adjacency hydration are therefore outside the query measurement. First invocation includes query/JIT/code generation cold costs, but is not a disk-cold store measurement. Explanations and dynamic dense metrics are collected after timing, so telemetry does not prewarm that first invocation. An untimed explanation documents the observed route for that configured query; it is not instrumentation of every timed invocation.

## Try the branch

Use a JDK 25 RDF4J checkout of this branch. The flag defaults to off. To try it, pass
`-Drdf4j.lmdb.nativeDenseIds.enabled=true` to the JVM that runs RDF4J, with LMDB native execution
and direct adjacency available. `-Drdf4j.lmdb.nativeDenseIds.maxBytes=33554432` sets the optional
per-state path or per-build star cap. The shared query memory budget still applies.
This is an experiment, not a default change or an on-disk migration.

## Build and test prerequisites

Use JDK 25 and Python 3.12 or newer. No new production dependency or POM is introduced. The normal Maven module build remains the preferred integration gate in a complete build environment. In this session, incomplete Maven plugin/dependency caches prevented that route, so these helpers implement an explicit, auditable fallback:

1. Verify an existing RDF4J CI runtime JAR against its adjacent `provenance.json`.
2. Remove **all** old class files from each affected production module namespace, including old tests, while retaining the unchanged separate GeoSPARQL module.
3. Compile **all** Java sources in `core/queryalgebra/model`, `core/queryalgebra/evaluation`, `core/rio/turtle` and `core/sail/lmdb`, in dependency order. This prevents old query API classes from hiding missing compilation changes.
4. Record commands, source hashes, source archives, compiler output, dependencies and class counts.
5. Freeze compiled classes and Git-tree resources; every historical execution verifies their hashes.
6. Compile selected JUnit tests from a copied source tree and run the declared JUnit/Mockito versions with standard JUnit XML reports.

This is complete source compilation of the four affected modules against verified unchanged dependencies. It is **not** a full Maven reactor build or a Surefire execution. The helper records POM differences for review; it does not prove arbitrary future dependency-version compatibility. Reassess its module list and dependency provenance if upstream changes outside those four modules.

The session's upstream revision was `bbf6e0847c0c2cf3dc9deb718a0031aecf7776f4`. The dependency runtime came from upstream CI revision `7d99941763c310a835844b7217dfab7a82296d3b`, SHA-256 `2bafb5fb0e4633068bd2d8498f9f73edd55e72d9ba60ad775be1059aac7fe5e1`. Production changes between these revisions were confined to the rebuilt modules; module POMs and dependency versions were unchanged. The upstream root POM change added quick-profile packaging options.

The final benchmark's complete-source fingerprints are `70cdea44b4c4581e12bdfc5b40fe8689acb6bd6e09877137bed5e1865b6b2a2a` for unmodified main and `0bfb6701f53b4d07a2cd3e574084631ff79237a74007c4a4ae4a6792eaeaf810` for the integrated candidate. The candidate's matching gate passed 212 tests. Every campaign manifest repeats the exact frozen-receipt hashes and JDK version; exploratory earlier candidates retain distinct receipts.

Example setup, using your checkout and verified artifact locations:

```bash
NATIVE_IDS_REPO=/path/to/rdf4j
NATIVE_IDS_JDK=/path/to/jdk-25
NATIVE_IDS_OUT=/path/to/validation-output
NATIVE_IDS_RUNTIME=/path/to/verified/jmh-benchmarks.jar

# Standard path: run from a complete checkout with Maven and its dependencies available.
cd "$NATIVE_IDS_REPO"
JAVA_HOME="$NATIVE_IDS_JDK" mvn -Dmaven.repo.local=.m2_repo -pl core/sail/lmdb -am -DskipTests install
JAVA_HOME="$NATIVE_IDS_JDK" mvn -Dmaven.repo.local=.m2_repo -pl core/sail/lmdb \
  -Dtest=LmdbNativeDenseIdExecutionTest,LmdbNativeDenseStarTest,KernelDenseIdDomainTest,KernelDensePathStateTest,LmdbNativeDensePathWindowTest,NativeKernelExpansionCancellationTest,LmdbNativeKernelLoweringTest,LmdbNativeKernelHooksMemoryTest \
  verify

# Validated fallback used in this session:

python3 "$NATIVE_IDS_REPO/scripts/native-id-integration/compile_main.py" \
  --repo "$NATIVE_IDS_REPO" --runtime "$NATIVE_IDS_RUNTIME" \
  --jdk "$NATIVE_IDS_JDK" --output "$NATIVE_IDS_OUT"

python3 "$NATIVE_IDS_REPO/scripts/native-id-integration/prepare_test_tools.py" \
  --output "$NATIVE_IDS_OUT"
```

The first Maven command installs prerequisite reactor artifacts with test execution skipped; the second executes only the selected LMDB test module, without `-am` or quiet output. The fallback commands can also run from the four-module sparse checkout used in this session. They do not substitute fabricated Maven/Surefire reports for the actual JUnit launcher evidence.

Run compilation on the unmodified upstream tree first and preserve its printed manifest path. Freeze it before editing production sources:

```bash
python3 "$NATIVE_IDS_REPO/scripts/native-id-integration/freeze_main.py" \
  --repo "$NATIVE_IDS_REPO" --manifest /path/to/baseline-main/manifest.json \
  --output "$NATIVE_IDS_OUT/baseline-frozen.json"
```

After applying the prototype, rerun `compile_main.py` and freeze its new manifest to `candidate-frozen.json`. Production sources must remain stable during compilation. The freeze helper refuses to overwrite an existing receipt. Test sources are copied before compilation, so later independent test edits do not alter that execution's evidence.

```bash
python3 "$NATIVE_IDS_REPO/scripts/native-id-integration/run_tests.py" \
  --repo "$NATIVE_IDS_REPO" --jdk "$NATIVE_IDS_JDK" --output "$NATIVE_IDS_OUT" \
  --frozen-main "$NATIVE_IDS_OUT/candidate-frozen.json" --label candidate-gate \
  --select-class org.eclipse.rdf4j.sail.lmdb.evaluation.LmdbNativeDenseIdExecutionTest \
  --select-class org.eclipse.rdf4j.sail.lmdb.evaluation.LmdbNativeDenseStarTest \
  --select-class org.eclipse.rdf4j.sail.lmdb.evaluation.codegen.KernelDenseIdDomainTest \
  --select-class org.eclipse.rdf4j.sail.lmdb.evaluation.codegen.KernelDensePathStateTest \
  --select-class org.eclipse.rdf4j.sail.lmdb.evaluation.LmdbNativeDensePathWindowTest \
  --select-class org.eclipse.rdf4j.sail.lmdb.evaluation.NativeKernelExpansionCancellationTest \
  --select-class org.eclipse.rdf4j.sail.lmdb.evaluation.LmdbNativeKernelLoweringTest \
  --select-class org.eclipse.rdf4j.sail.lmdb.evaluation.LmdbNativeKernelHooksMemoryTest
```

The script prints the immutable execution directory containing `manifest.json`, `test.log`, `test-sources.zip` and `reports/TEST-junit-jupiter.xml`. Historical baseline tests use `--frozen-main baseline-frozen.json`. Individual methods use repeated `--select-method fully.qualified.Class#method` arguments.

## Run a query comparison

Preview the plan without compiling, opening stores or measuring:

```bash
python3 "$NATIVE_IDS_REPO/scripts/native-id-integration/benchmark.py" \
  --baseline "$NATIVE_IDS_OUT/baseline-frozen.json" \
  --candidate "$NATIVE_IDS_OUT/candidate-frozen.json" \
  --jdk "$NATIVE_IDS_JDK" --output "$NATIVE_IDS_OUT/query-campaign" \
  --case star-full-4 --case chain-distinct-count --case path-tiny \
  --strategy automatic --strategy interpreted --forks 3 --plan-only
```

Use `--verify-only` to compile the harness, evaluate each selected fixture and capture telemetry without collecting timing samples. It is useful for discovering baseline dispatch limitations. A nonzero JVM exit fails the campaign and preserves its command and raw log; it is not converted into an apparent speedup or a silent skip.

Pre-create every timed fixture in a separate `--verify-only` campaign with the same explicit `--stores` directory. The runner rejects missing fixture markers before timing, and the JVM rejects a timed invocation that bulk-loaded its own store. This prevents untimed fixture construction in the first variant from warming only that process's compiler, allocator and insertion paths. Each timed `SETUP` must report `fixture_loaded_in_this_process=false`.

Actual timing requires a successful semantic test manifest for the **same candidate production source hash**:

```bash
python3 "$NATIVE_IDS_REPO/scripts/native-id-integration/benchmark.py" \
  --baseline "$NATIVE_IDS_OUT/baseline-frozen.json" \
  --candidate "$NATIVE_IDS_OUT/candidate-frozen.json" \
  --semantics-receipt /path/to/candidate-gate/manifest.json \
  --jdk "$NATIVE_IDS_JDK" --output "$NATIVE_IDS_OUT/query-campaign" \
  --stores "$NATIVE_IDS_OUT/query-stores" \
  --case star-full-4 --case star-full-8 --case star-full-16 \
  --case star-selective-16 --case star-sparse-16 \
  --case chain-repeated --case chain-distinct-count --case chain-same-count \
  --case path-tiny --strategy automatic --forks 3 \
  --samples 5 --warmup-ms 3000 --measure-ms 500
```

Use a fresh output directory for every campaign. Optional repeated `--variant`, `--strategy`, `--lifecycle` and `--case` arguments narrow the matrix. `--all-cases` selects every fixture. `--size` overrides fixture size for verification or scaling studies. `--heap`, `--processors` and `--timeout` control identical JVM settings across variants. Run measurement campaigns without simultaneous compilation, tests or other CPU-intensive work.

The driver launches one JVM at a time, randomizes case order deterministically, and rotates variant order across forks to balance positions. A shared store-directory lock prevents another instance of this driver from timing against the same stores concurrently. All commands, source hashes, raw logs, parsed records and expected outputs are retained. It checks that query text, expected rows and expected aggregate/checksum agree across variants.

`summary.json` and `summary.csv` contain the median of per-fork sample medians, individual fork medians, separate first invocation durations, phase timings, allocation, actual routes and dense metrics. Speedup is reference time divided by current time: a value above one means faster. `candidate-off` versus `baseline-off` is the disabled overhead control. Keep the fork distributions, cold results and refusal cases alongside the headline medians; this fixture study does not establish production workload performance or statistical confidence intervals.

The `allocation_scope` field is deliberately limited to the current evaluation thread, including harness result consumption. Native memory and helper/background threads are not inferred from that metric. Dense telemetry reports its own build/reservation counters separately.

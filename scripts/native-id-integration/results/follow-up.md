# Dense execution IDs: follow-up checkpoints

The source, tests, and follow-up changes are on the experiment branch based on
HASMAC main `bbf6e0847c0c2cf3dc9deb718a0031aecf7776f4`. The flag remains off by
default. No persistent term-ID encoding or store format changed.

1. Dense path aggregates count coordinates without decoding each result to its
   canonical ID. Row-producing paths still decode when they emit. The aggregate
   checks cancellation and snapshot validity during traversal and before
   releasing the count.
2. A full star column uses its already captured degree vector, without a
   second copy. On the 16-predicate fixture (4,096 roots each), the build
   charged 1,588,736 bytes before and 1,064,064 after: 524,672 bytes less,
   or 33.0%. This is operator accounting, not a whole-JVM memory figure.
3. Otherwise-wide star grids can discard bit positions proven to be invariant
   across all observed keys. This preserves identity and order, and does not
   interpret persisted term-kind bits. Genuinely sparse grids still decline
   under the existing span and admission limits.

## Exact-result benchmark

Two isolated JVMs per arm, run reference–candidate–candidate–reference, one JVM
at a time. Corretto 25.0.5.1+2, 768 MiB heap, four active processors, 3 seconds of
warmup and five windows of at least 500 ms. Complete serial SPARQL operations,
including prepare, native planning, evaluation and result consumption. The
fixture was set up separately, and each invocation checked the exact expected
result. Dense IDs were enabled on both sides. JAR and loaded class hashes,
first queries and route checks are in the [receipt](follow-up-receipt.json);
the 60 warm windows are in [the samples](follow-up-samples.csv). No pilot rows
were pooled with these measurements.

The reference is the imported prototype for the homogeneous star and chain,
and the immediately preceding implementation with degree reuse for mixed roots.
Each cell is the median of two per-fork medians. The ranges are the two fork
medians, not confidence intervals.

| Fixture | Reference warm ms (range) | Final warm ms (range) | First complete query (reference → final), ms |
| --- | ---: | ---: | ---: |
| 16-predicate star, 4,096 IRI roots | 19.17 (18.81–19.53) | 15.93 (15.58–16.27) | 605.0 → 602.9 |
| 4-predicate star, 4,096 IRI and 4,096 blank-node roots | 13.90 (13.60–14.20) | 4.54 (4.26–4.82) | 700.3 → 582.4 |
| 4,096-node chain, COUNT from 32 distinct starts | 9.33 (9.31–9.34) | 5.42 (5.39–5.44) | 726.6 → 751.1 |

The mixed fixture returned exactly 131,072 in both variants. The reference
fell back after trying to build the star projection. The final build used
16,384 coordinates and stayed on the dense route. The repeated-start chain
used one dense build and 27 dense traversals in both variants.

First-query time includes JVM warmup and code generation, not cold storage.
This bounded serial replay does not establish parallel throughput, a general
cold-start gain, or a case for enabling the experiment by default. For truly
sparse grids the cost of capturing roots before declining is still an open
question; isolate that cost before adding a heuristic.

## Validation

The imported prototype built through the 64-module Maven reactor and passed
its 212-test selection. The final code commit (see receipt) passed 270 selected
LMDB tests with no failures, errors or skips. That is not a full LMDB test suite.
Run the test selection after a JDK 25 reactor install as described in
[the reproduction guide](../README.md):

```sh
mvn -pl core/sail/lmdb -Pquick -DskipTests=false -DforkCount=1 \
  -Dtest=LmdbNativeDenseIdExecutionTest,LmdbNativeDenseStarTest,KernelDenseIdDomainTest,KernelDensePathStateTest,LmdbNativeDensePathWindowTest,NativeKernelExpansionCancellationTest,LmdbNativeKernelLoweringTest,LmdbNativeKernelHooksMemoryTest,KernelPathAllocationTest,KernelExpansionContractTest,KernelAdjacencyCursorTest \
  package
```

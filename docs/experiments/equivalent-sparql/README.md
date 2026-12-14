# A projection-only subquery turns 64 answers into 262,144 edge probes

RDF4J performance experiment · 14 December 2026 · [upstream main at 457c85e4](https://github.com/eclipse-rdf4j/rdf4j/commit/457c85e402b102e13c3cd2fa50445878acab9324) · No engine changes.

**Look at the shared restriction join before tuning a native kernel.** In this two-hop example, moving two triple patterns inside a subquery preserved every answer but made the query take 424–466 ms instead of 2.88–4.00 ms at 8,192 subjects. Reversing the original pattern order did not have that effect. The repeated scan also occurred with native evaluation and adjacency both off.

## The smallest pair tested

The flat query:

```sparql
PREFIX e: <urn:eq:>
SELECT ?s ?bucket WHERE {
  ?s e:flag e:yes .
  ?s e:edge ?dest .
  ?dest e:bucket ?bucket .
}
```

The same join with all inner variables projected, no DISTINCT or slicing:

```sparql
PREFIX e: <urn:eq:>
SELECT ?s ?bucket WHERE {
  ?s e:flag e:yes .
  { SELECT ?s ?bucket ?dest WHERE {
      ?s e:edge ?dest .
      ?dest e:bucket ?bucket .
  } }
}
```

In these positive basic graph patterns the subquery retains every shared and local variable and every row. Joining its multiset with the flag relation produces the same answers, including multiplicity. This is not a general rule for flattening subqueries with grouping, DISTINCT, slicing, aliasing, hidden variables, side effects or non-determinism.

## Primary measurement: native LMDB with adjacency ready

Times are median milliseconds to drain and close. Each cell is **JVM 1 / JVM 2**, 12 rounds in each. The figures are separate medians, not the extremes of all samples.

| Shape | Subjects | Flat | Reversed flat | Projection subquery |
|---|---:|---:|---:|---:|
| Chain | 1,024 | 3.96 / 2.00 | 4.18 / 2.59 | 53.44 / 44.70 |
| Chain | 8,192 | 2.88 / 4.00 | 3.13 / 4.57 | 466.29 / 423.62 |
| Star | 1,024 | 3.66 / 1.91 | 3.17 / 2.01 | 4.04 / 2.58 |
| Star | 8,192 | 2.51 / 3.45 | 2.39 / 3.22 | 3.62 / 4.52 |
| Grouped star | 1,024 | 4.74 / 3.08 | 4.55 / 2.88 | 10.72 / 7.57 |
| Grouped star | 8,192 | 4.26 / 5.16 | 4.07 / 5.08 | 40.90 / 37.69 |

- The chain subquery was slower than flat in all 48 paired rounds across both scales. At 8,192 subjects, the within-fork ratios of medians were about **162× and 106×**. First row took only 3.25 / 3.89 ms vs 2.54 / 3.39 ms flat. A first-row benchmark would miss the problem.
- At 8,192, chain subquery allocation was 518.5 / 506.5 MiB per drain, vs 0.525 / 0.529 MiB flat. These are JVM-wide allocated-byte deltas, not retained heap or an operator's footprint. At 1,024 the subquery allocated 63.8 / 63.7 MiB. GC occurred during some samples and is included.
- Statement lookup hits on the repository's adjacency account during the large chain subquery were 262,147 / 262,179 (flat 23 / 23). These include any planning and auxiliary work in the window. They are not the exact edge-open counter; see the separate telemetry below. Planner-stat hits and exact misses are separate columns. The five instrumented native spill counters stayed at zero. That does not rule out other mechanisms or temporary storage.
- The star is a counterexample to treating all subqueries as slow. The grouped star has its own effect worth following up. Its replay reported irAggregate/nativePhysicalCells rather than the flat singleSlotGroups; the chain explanation below should not be assumed to apply to it.

## Mechanism checks, separate from timing

The executed 8,192-subject [chain replay](results/operator-counts.csv) showed a **RestrictionBindJoinIteration** with a right-side projection/exported-slots certificate. The native batch reported in this plan handles the flag pattern, not the whole join. Its inner JoinIterator starts with **bucket**, which does not mention the restricted subject. For each flagged subject it reads all 8,192 bucket rows, then probes edge for that subject and each destination. That is 32 × 8,192 = 262,144 edge opens for only 64 matches. The flat replay reported packedFtree(serial). The corresponding 1,024-subject replay opened edge 32,768 times.

In [40 untimed controls](results/controls/controls.csv), the same chain subquery was replayed with 8 or 32 flagged subjects on 8,192 subjects. The counts below are per-operator opens and rows from separate telemetry, not timings, byte estimates or store-level adjacency hits.

| Flags | Native | Adjacency | Bucket opens | Bucket rows | Edge opens | Output rows |
|---:|---|---|---:|---:|---:|---:|
| 8 | off or on | off or on | 8 | 65,536 | 65,536 | 16 |
| 32 | off or on | off or on | 32 | 262,144 | 262,144 | 64 |

Each row covers all four configurations. Reversing just the inner text left the repeated work in place. Moving the bucket pattern **outside** the subquery, leaving only the edge pattern inside, reduced the native + adjacency replay with 32 anchors to 32 edge opens and 64 bucket opens, same bag. Keeping the flag in the same scope as the whole chain is another tested shape. The runner generates all three query texts (see [Mechanism.java](Mechanism.java)): `split` moves the bucket pattern out, `inside` moves the flag pattern in, and `swap` reverses the inner pattern order.

### Why inspect the pricing?

The large replay estimated **32** restriction opens correctly, but preferred about **371,020** full-work units for restriction to **268,812,320** for independent evaluation. These are model units, not nanoseconds. The [ordinary cost branch](https://github.com/eclipse-rdf4j/rdf4j/blob/457c85e402b102e13c3cd2fa50445878acab9324/core/queryalgebra/evaluation/src/main/java/org/eclipse/rdf4j/query/algebra/evaluation/impl/restrictions/RestrictionJoinCost.java#L85-L109) treats an assured seek anywhere in the receiver as a reason to discount probe work. [Independent work and the choice](https://github.com/eclipse-rdf4j/rdf4j/blob/457c85e402b102e13c3cd2fa50445878acab9324/core/queryalgebra/evaluation/src/main/java/org/eclipse/rdf4j/query/algebra/evaluation/impl/restrictions/RestrictionJoinCost.java#L230-L244) use twice the inner row estimate plus the outer count. Here that price implies **134,406,144** inner rows, while the generated graph has exactly **16,384** inner solutions (two edges per subject, one bucket per destination). The inner relation has no cross product. The source also shows [the selected evaluator](https://github.com/eclipse-rdf4j/rdf4j/blob/457c85e402b102e13c3cd2fa50445878acab9324/core/queryalgebra/evaluation/src/main/java/org/eclipse/rdf4j/query/algebra/evaluation/impl/evaluationsteps/JoinQueryEvaluationStep.java#L176-L205) and [the per-left-row probe](https://github.com/eclipse-rdf4j/rdf4j/blob/457c85e402b102e13c3cd2fa50445878acab9324/core/queryalgebra/evaluation/src/main/java/org/eclipse/rdf4j/query/algebra/evaluation/impl/restrictions/RestrictionBindJoinIteration.java#L108-L145). The pricing diagnosis is an inference from source and replay; those counts alone do not tell us which alternate plan is fastest.

**Same-text check.** On a separate JVM, same 8,192 dataset, native and adjacency both on, unchanged projected chain, reopen the store A–B–B–A with two warmups and four measured evaluations per period:

| Period | GraphJoinOptimization | Median ms | JVM allocation MiB | Telemetry replay |
|---:|---|---:|---:|---|
| 1 | AUTO | 326.86 | 466.45 | restriction join, native batch on flag |
| 2 | FORCE_INDEPENDENT | 61.84 | 25.66 | irKernelInterpreted |
| 3 | FORCE_INDEPENDENT | 37.18 | 25.61 | irKernel |
| 4 | AUTO | 333.31 | 506.45 | restriction join, native batch on flag |

The ranking is opposite the cost estimate on this fixture. The policy changed the available native route, and compilation differed between periods. This is a diagnostic, not an isolated measurement of hash join, a global setting recommendation, or evidence that a patch works. See [policy samples](results/policy/policy.csv).

## What to do next

1. Add the chain and star as opposite controls for restriction costing. Check exact bags and bound repeated access with instrumented operator opens, not CI wall time. Keep the default projected query, its swapped inner order and a duplicate-producing case. Compare the exported subject with the **first executable** access, not just the union of seekable names.
2. For safe inner BGPs, test starting the probe from the restricted edge, then resolving its two destinations. Compare that with one independent execution. Account for any unkeyed prefix that the current probe must scan per outer row; independently improve inner join cardinality. Preserve lexical scope, multiplicity and nullable-variable behavior. Do not push constraints indiscriminately through arbitrary projections.
3. Separately measure grouped-star scaling and actual work by native physical operator. Check dense anchors, skew, repeated keys and LIMIT 1 before calling any policy change an improvement.

## Evidence and reproduction

This is a small, deterministic adaptation of [AMOEBA's equivalent-query testing idea](https://arxiv.org/abs/2105.10016). No general rewrite engine or search is claimed. One seed shape each for star, chain, grouped star; two mutations each: reverse the three positive patterns, or enclose the final two in a subquery projecting every variable. For each of N subjects: one bucket (7i + floor(i/32)) mod 23, two distinct tags, two edges to (i+1) and (i+17) mod N. Every N/32-th subject has the flag, giving 5N + 32 statements (5,152 / 40,992). Store format 8, default graph, forceSync false, 128 MiB triple and value maps, 256 MiB max adjacency. A fresh synthetic store per scale/fork; seed, close, reopen generic with native and adjacency disabled, then reopen both enabled and await ready. No real repository used.

- **Oracle:** arithmetic expected multiset with exact column names, IRI strings, and typed count literals. Full multiset equality is checked on every ordinary evaluation, including warmup; SHA-256 is a secondary cross-run check. Star returns 64 rows / 32 distinct mappings, chain 64 / 64, grouped star 23 / 23. Generic LMDB independently returned the same bags in 36 checks. All 432 measured native calls, 216 main warmups, 40 ordinary mechanism calls, 16 policy samples and 8 policy warmups passed. Telemetry replays are separate evaluations and are not counted as bag checks.
- **Measurement:** six balanced warmup rounds, then 12 rounds with all six variant permutations twice per shape; shape order rotates. Fork 1 small then large, fork 2 large then small, offset three. A fresh tuple query is prepared before each timer. Timer covers evaluate through full consumption, canonicalization into a TreeMap and close; excludes parsing/preparation, expected bag construction, comparison and hashing. 50 s query limit for measured evaluations. Telemetry is replayed after the main timed rounds, not inside each sample. No assertion that every timed sample picked the same physical plan.
- **Environment:** Linux x86-64 cloud VM, AMD EPYC 9V74 reported, Corretto 25.0.5.1+2-LTS, G1, 768 MiB fixed heap, four active processors as seen by Java, LMDB files on tmpfs. Shared machine, not pinned; other JVM work overlapped part of the main run. Two forks are enough to reproduce this large discrepancy, not to rank small differences or extrapolate production latency. No inference about disk I/O, regressions between releases, or the size of retained heap.
- **Files:** The [first](results/fork1/samples.csv) and [second](results/fork2/samples.csv) forks, [mechanism samples](results/controls/controls.csv), [operator counts](results/operator-counts.csv) extracted from separate executed plans, and [policy samples](results/policy/policy.csv) are included. The runner generates the full query text and executed plans. The Java harness accesses internal counters of this revision. No production code changes.

Verify the shipped evidence with Python 3 (no dependencies):

```sh
python3 summarize.py results
```

To rerun, use the published experiment checkout (parent = tested revision and only this folder added), or a clean, separate checkout at the tested revision. Use Maven 3.9.11, JDK 25 with JAVA_HOME and PATH set, Python 3 and Bash. From the checkout use an isolated Maven repository to avoid mixing snapshot jars:

```sh
export RDF4J_ROOT="$PWD"
M2=$(mktemp -d)
mvn -B -ntp -Dmaven.repo.local="$M2" -pl core/sail/lmdb,core/sail/memory -am \
    -DskipTests -Dspotless.skip=true -Dcheckstyle.skip=true -Pquick install
mvn -f core/sail/lmdb/pom.xml -Dmaven.repo.local="$M2" \
    -Dtest=LmdbAdjacencyHeapRetentionTest surefire:test
```

Then run `bash run.sh` from this experiment directory. It uses the test's Surefire XML java.class.path (verified identical to the measured classpath), or a supplied RDF4J_CP of absolute paths. The test only provides a classpath. The runner writes to a fresh temporary directory and leaves outputs there for inspection. The measured run used the corresponding Java invocations individually. If you are testing another revision, recheck the internal metrics and controls before adapting. No binary dependencies or database files are included.

# Shared execution coordinates in the LMDB native engine

## Scope

This branch integrates the dense-ID experiment into actual native query execution on upstream main
`bbf6e0847c0c2cf3dc9deb718a0031aecf7776f4`. The initial implementation is opt-in:

```text
-Drdf4j.lmdb.nativeDenseIds.enabled=true
-Drdf4j.lmdb.nativeDenseIds.maxBytes=33554432
```

The enable flag defaults to false. The byte cap defaults to 32 MiB. Existing native-engine and adjacency configuration
still applies. The flag enables optional representations inside admitted execution routes; it does not force the
optimizer to choose a native strategy or make an unsupported algebra shape lowerable.

There is no persistent value-ID or store-format change. Stored 64-bit IDs remain the authority for RDF term identity.
An execution ID is an integer coordinate within one owned relation. Its owner supplies the information that the bare
integer cannot carry: source, term authority, snapshot, predicate, direction, context selection, and lifetime. Codes
are never compared across independent domains or returned as RDF values.

## Repeated paths

The generated resumable row kernel, generated aggregate kernel, interpreter, and weighted path-count memo all use
the same `KernelExpansionCursors.Path` implementation. Existing lowering rules still govern graph scope, endpoint
bindings, direction, and zero-length legality.

The first traversals use canonical IDs and the existing primitive discovered set. Only normal, complete exhaustion
contributes evidence to conversion admission. Early close, incomplete coverage, and cancellation do not contribute.
Promotion requires at least two completed traversals and accumulated work of at least:

```text
max(2048, 4 * (complete relation key count + complete relation quad count))
```

The work counter describes executed canonical traversal work. It is not a promise that a future traversal is large;
the threshold is a conservative initial heuristic that must be assessed with full-query measurements. A single start
and small searches in a much larger relation remain on the canonical representation. For `p*`, the initial identity
result is returned before promotion, protecting a zero-length result consumed by `LIMIT 1`.

After admission, `KernelDensePathState` builds detached CSR arrays. The domain includes both root IDs and neighbor
IDs, so object-only endpoints have valid coordinates. Context filtering happens while building edge arrays. Duplicate
quad edges can remain in those arrays: visited bits give path endpoints their required set semantics. The build never
changes the multiplicity of incoming solution mappings.

`KernelDenseIdDomain` sorts canonical IDs in unsigned order and removes duplicates. It uses arithmetic coding only
after proving that every unique member belongs to one complete arithmetic progression. General domains use an exact
primitive hash index. The canonical-ID array, or the proven progression, reconstructs the original 64-bit value at
egress. Unsigned ordering is solely an implementation detail of the bijection; it does not implement SPARQL ordering,
numeric equality, datatype comparison, or RDF term canonicalization.

Each admitted context entry has a reusable visited bitmap, an integer DFS stack, and a list of touched bitmap words.
Reset clears touched words only. One activation leases a workspace exclusively. Reentrant use falls back to the
canonical cursor while that workspace is busy. Positive-length cycles return the start only when an accepted edge
actually reaches it. A missing start in the predicate domain does not remove an already legal `p*` identity result.

### Snapshot and ownership

`NativeExecutionContext.nativeState` owns the state. Its key includes the evaluation source, term authority, worker
thread, private planner attempt, predicate, and direction. Up to four exact context selections reside in one state.
The source must expose a stable graph-view validator, which is checked before construction and reuse and during
traversal. Borrowed adjacency views never escape the activation that supplied them. A compiled plan cannot retain
the converted graph from a previous evaluation.

The kernel context has a fixed-size last-adjacency lookup cache. It creates no array proportional to unrelated
adjacency requests, and non-path kernels do not allocate path state. The evaluation context remains the authoritative
owner when a kernel switches between path sites.

`NativeAdjacency.completeRelationForExecution()` is an explicit borrowed capability. Its default is unavailable.
Complete direct and decoded views return themselves. Key/page producer windows delegate to their complete underlying
relation, because reachability must be allowed to leave the producer's start range. Exact key and quad counts are
required before conversion. Unknown overlay quad metadata declines before a potentially expensive merged-key count.

### Memory and cancellation

The optional cap applies to one source/predicate/direction/worker/attempt state, across its context entries. It includes
retained graph state, construction scratch, and traversal workspace. All states also draw from the existing shared
query ledger, so their aggregate use competes with other operators under the normal query allowance. Optional
reservation does not force another operator to spill or reclaim memory.

The complete construction peak is reserved before graph arrays are allocated. After construction the reservation is
reduced to the conservative retained footprint. Denial leaves the existing route available. An active workspace keeps
its memory charged if its owner closes; final release waits for the activation to close. Traversal and conversion
poll query cancellation and private planner deadlines. Real cursor-release failures are preserved even when the
operation stopped with a suppression-disabled cancellation signal.

## Independent star counts

`LmdbNativeDenseStar` plugs into `MultiJoinPlan.openProjected`, the shared marginal projection boundary, and the
already-selected factorized aggregate strategy for global non-DISTINCT `COUNT(*)`. It currently
admits 4–32 required fixed-predicate patterns sharing one unbound subject, with fresh independent object variables.
Filters, ranges, bound leaves, aliases, repeated object variables, incoming bindings to produced slots, variable
predicates, and variable graph outputs decline. Each predicate needs at least 512 physical roots. Context restrictions
must agree: either unrestricted, one fixed context, or a compatible constant context. Multiple fixed contexts and
unknown named-graph scopes retain the existing route.

This route reads root IDs and exact quad multiplicities. It does not materialize object neighbor arrays or RDF Value
objects. Unrestricted counts preserve copies of the same SPO in different contexts. Restricted counts inspect context
metadata, including common-context spans, while retaining every matching quad. A set-membership Boolean would be
incorrect for a leaf whose matches have multiple context copies.

The root IDs determine a common coordinate grid. Unlike the path arithmetic domain, this grid may contain holes:
predicate-presence bits prove membership. Positive, strictly ascending keys first try a shared affine shift.
If that grid is too wide, the union of `key XOR minimum` across all captured keys proves exactly which absolute bit
positions ever vary. Deleting the invariant positions preserves the highest differing bit of any pair, so it preserves
both identity and order without assuming a persisted term-tag layout. Both mappings require coordinates below
`2^24` and a span less than four times the sum of physical root counts; a still-wide grid declines.

Each predicate has a presence bitmap. A full column reuses its captured degree array because sorted position equals
coordinate. A partially populated count column is dense when roots occupy at least one quarter of the grid;
otherwise it retains compact counts indexed by bitmap rank. Per-word rank prefixes use unsigned shorts through
65,535 roots, then integers. All required presence words are intersected before any count product is formed. This
prevents a missing late leaf from causing an overflow in a result that is actually empty. Surviving root products and
their sum use the existing factorized COUNT overflow behavior.

The complete build peak is reserved from the shared query ledger, under the same configured per-build byte cap.
Graph arrays, cursors, probe, and reservation are released before the scalar count escapes. The result cursor preserves
ordinary bag replay; a weighted consumer can consume the remaining multiplicity in one call.

The shared marginal adapter admits one empty exact-weight channel only. Presence-only or mixed marginal requests
decline before computing the bag count, so an unobserved product cannot introduce an overflow into `DISTINCT` or
other presence-only consumers. Existing stronger type/domain producers remain ahead of this route in lowering.

The ordinary factorized aggregate can use the same helper without changing the dispatcher's proposal or cost quote.
This matters because automatic dispatch selected `factorizedTail` for the measured star fixtures and otherwise never
reached the IR projection. Its narrow adapter requires no group keys and only equivalent non-DISTINCT `COUNT(*)`
specifications. It preserves all aliases, HAVING's anonymous copies, and the single zero-valued global group for an
empty intersection. Other aggregate combinations retain the existing producer. The enclosing strategy still owns
its tail, private planner attempt, cleanup, and result publication. Its execution description records
`prefix=denseCoordinates` when the optional projection actually completes.

Root counting has a different completeness rule from reachability. A star count must not widen its producer domain.
It therefore requires that the borrowed view itself prove completeness and declines a window whose capability
returns a different full relation.

## Runtime evidence

Query execution explanations expose these dynamic metrics when runtime telemetry is enabled:

| Metric | Meaning |
| --- | --- |
| `nativeDensePathBuildsActual` | Completed detached path relation builds |
| `nativeDensePathTraversalsActual` | Activations that used a converted relation |
| `nativeDensePathRetainedBytesActual` | Sum of conservative retained bytes recorded at builds |
| `nativeDensePathDeclinesActual` | Conversion attempts declined after eligibility evidence |
| `nativeDenseStarCountsActual` | Completed star count projections |
| `nativeDenseStarRootRowsActual` | Physical root metadata rows considered by completed nonempty builds |
| `nativeDenseStarCoordinatesActual` | Coordinate-grid sizes recorded by completed nonempty builds |
| `nativeDenseStarRankColumnsActual` | Sparse columns using bitmap rank |
| `nativeDenseStarBuildBytesActual` | Sum of conservative peak claims recorded by completed nonempty builds |

These are cumulative execution counters, not live memory gauges. A query explanation may mirror the same metric on
multiple plan nodes. Do not sum mirrored copies; the tests and harness take the maximum reported value for each metric.

## Internal API boundaries

New implementation classes remain package-private except where real cross-package or generated-code callers require
visibility. The existing public interfaces are engine integration contracts; this feature adds no supported external
application configuration API or persisted format.

| Declaration | Why it crosses a package boundary |
| --- | --- |
| `NativeAdjacency.completeRelationForExecution()` | Storage implementations, evaluation wrappers, and code-generated path execution share the explicit completeness capability. It is annotated for internal use. |
| `KernelDensePathState` and its factory/metrics bridge | Evaluation bindings create query-owned state; codegen-package cursors and generated classes consume it. The type is experimental and internal. |
| `KernelContext.withDensePathFactory` / `densePathState` | Evaluation installs the lazy binding; generated Java and interpreted kernels resolve it. |
| New `KernelExpansionCursors.Path` and `KernelPathCountMemo` overloads | Generated/interpreted row and aggregate entry points pass state through a shared traversal implementation; prior overloads remain available. |

`KernelDenseIdDomain`, its methods, star columns, and projection adapters are package-private or private. Complete-view
overrides use the public visibility required by their interface and preserve the borrowed-lifetime contract.

## Validation and performance interpretation

The E2E tests compare exact `BindingSet` bags against the generic engine and closed-form results. Strict interpreted
and generated strategy tests also require positive dynamic engagement counters. Separate tests cover parallel bags,
snapshot readers after a writer commits, explicit/inferred views, graph copies, lexical identities, nullable inputs,
cycles, zero-length paths, disabled admission, small budgets, early close, cancellation, and failure cleanup.

Primitive tests cover affine holes, rank boundaries, scalar replay, presence-only marginals, complete-relation proof,
key/page windows, arithmetic and hashed domains, source invalidation, nested workspace use, and switching path sites.
The regression evidence includes the originally failing native-engagement assertions and focused failures found
during integration, rather than treating pre-change compilation errors as behavioral evidence.

The benchmark harness compares immutable baseline, candidate with the feature disabled, and candidate with it enabled.
It consumes complete query results and verifies their checksums/counts. Preparation, evaluation, first invocation,
allocation, and GC evidence are recorded separately. Conversion is included in evaluation. Forced-tier measurements
identify implementation effects; automatic-dispatch measurements show the planner's actual choice. Unsupported forced
cells are reported as unsupported rather than changing the query to manufacture operator fusion. See the benchmark
README and final report for exact commands, provenance, and measured limits.

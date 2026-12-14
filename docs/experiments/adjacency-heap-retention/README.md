# LMDB adjacency heap-retention control

This non-production experiment is pinned to RDF4J main
[`457c85e4`](https://github.com/eclipse-rdf4j/rdf4j/commit/457c85e402b102e13c3cd2fa50445878acab9324).
See [the findings](RESULTS.md), [all 48 snapshots](samples.csv), and the
[primary before/after summary](summary.csv). No external dataset is required.

## Reproduce

Use Java 25, Maven 3.9 or newer, and Python 3. Run from the repository root with
`JAVA_HOME` set to the Java 25 JDK. The logs and data are local only.

```sh
mvn -B -ntp -pl core/sail/lmdb,core/sail/memory -am \
  -DskipTests -Dspotless.skip=true -Dcheckstyle.skip=true -Pquick install
mvn -B -ntp -f core/sail/lmdb/pom.xml -Dtest=LmdbAdjacencyHeapRetentionTest \
  -X surefire:test > /tmp/rdf4j-heap-surefire.log 2>&1
export RDF4J_CP="$(sed -n 's/^.*\[DEBUG\] test classpath:  //p' /tmp/rdf4j-heap-surefire.log |
  head -1 | sed -E 's/  +/:/g')"
test -n "$RDF4J_CP"
```

Run on a scratch copy so generated output does not touch the checkout:

```sh
probe="$(mktemp -d)"
cp docs/experiments/adjacency-heap-retention/{HeapRetentionControl.java,run.sh,summarize.py} "$probe/"
bash "$probe/run.sh" primary
bash "$probe/run.sh" early-close
python3 "$probe/summarize.py"
```

The original eight primary runs and four early-close runs used Amazon Corretto
25.0.5.1, G1, four active processors, and a 1 GiB initial and maximum heap.
Each fresh JVM pre-seeds the same 16,000 subject/object pairs, then commits
twelve SERIALIZABLE transactions of 16,000 unique statements. Hot hubs and
spread keys reuse identical dictionary terms; only row fan-out changes. The
LMDB maps start at 512 MiB (triples) and 256 MiB (values) to keep growth out of
the comparison. Adjacency is synchronous in PREFER mode, with a 1 GiB account.

The pinned arm holds a real adjacency-backed SNAPSHOT_READ statement iterator
from commit 4, consumes one row, and closes without draining after commit 12.
The early-close arm opens and reads the same query but closes it immediately.
Every run verifies the exact expected 192,000 live rows. The two focused
repository tests passed separately and cover the old-reader result contract.

Post-GC samples come from explicit full collections at idle checkpoints.
They are not allocation-rate, RSS, throughput or paging metrics. The
adjacency snapshot charge mixes native and modeled Java bytes; analyze it
separately from measured Java heap. The small synthetic control does not
diagnose a production import.

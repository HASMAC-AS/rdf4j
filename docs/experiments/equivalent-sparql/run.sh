#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${JAVA_HOME:?Set JAVA_HOME to a JDK 25 installation}"
if [[ -z "${RDF4J_CP:-}" ]]; then
  : "${RDF4J_ROOT:?Set RDF4J_ROOT to a clean, built checkout (see README.md), or supply RDF4J_CP}"
  tested=457c85e402b102e13c3cd2fa50445878acab9324
  checkout=$(git -C "$RDF4J_ROOT" rev-parse HEAD)
  if [[ "$checkout" != "$tested" ]]; then
    parent=$(git -C "$RDF4J_ROOT" rev-parse -q --verify 'HEAD^' || true)
    if [[ "$parent" != "$tested" ]] || git -C "$RDF4J_ROOT" diff --name-only "$tested" "$checkout" |
        grep -qv '^docs/experiments/equivalent-sparql/'; then
      echo 'Expected tested main or the experiment-only commit; see README.md.' >&2
      exit 1
    fi
  fi
  RDF4J_CP=$(python3 - "$RDF4J_ROOT" <<'PY'
import sys, pathlib, xml.etree.ElementTree as ET
path=pathlib.Path(sys.argv[1])/"core/sail/lmdb/target/surefire-reports/TEST-org.eclipse.rdf4j.sail.lmdb.LmdbAdjacencyHeapRetentionTest.xml"
print(ET.parse(path).find("./properties/property[@name='java.class.path']").get("value"))
PY
)
fi
tmp=$(mktemp -d "${TMPDIR:-/tmp}/eq-sparql.XXXXXXXX")
echo "Results and isolated DBs under $tmp"
mkdir -p "$tmp/classes" "$tmp/results"
"$JAVA_HOME/bin/javac" -proc:none -cp "$RDF4J_CP" -d "$tmp/classes" EquivalentPatterns.java Mechanism.java Policy.java
execute() {
  "$JAVA_HOME/bin/java" --enable-native-access=ALL-UNNAMED -Xms768m -Xmx768m -XX:ActiveProcessorCount=4 -XX:+UseG1GC \
     -cp "$tmp/classes:$RDF4J_CP" "org.eclipse.rdf4j.sail.lmdb.$1" "${@:2}"
}
for fork in 1 2; do
  if [ "$fork" = 1 ]; then sizes=(1024 8192); shiftby=0; else sizes=(8192 1024); shiftby=3; fi
  execute EquivalentPatterns "$tmp/results/fork$fork" "$tmp/db" 12 6 "$shiftby" "${sizes[@]}" >"$tmp/f$fork.log" 2>&1
  grep -E '^(JVM|Ready|[0-9]+-)' "$tmp/f$fork.log" | tee "$tmp/results/fork$fork/routes.txt"
done
execute Mechanism "$tmp/results/controls" "$tmp/db" >"$tmp/controls.log" 2>&1
execute Policy "$tmp/results/policy" "$tmp/db" >"$tmp/policy.log" 2>&1
python3 summarize.py "$tmp/results" | tee "$tmp/summary.txt"
echo "Verified. The databases are disposable. Results are under $tmp"

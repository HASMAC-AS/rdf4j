#!/usr/bin/env bash
set -euo pipefail
: "${JAVA_HOME:?Set JAVA_HOME to a Java 25 JDK}"
: "${RDF4J_CP:?Set RDF4J_CP to the exact main runtime classpath}"
cd "$(dirname "$0")"
mkdir -p classes
"$JAVA_HOME/bin/javac" -cp "$RDF4J_CP" -d classes HeapRetentionControl.java
mode=${1:-primary}
case "$mode" in
  primary) arms=('hot no-pin' 'spread pin' 'spread no-pin' 'hot pin');;
  early-close) arms=('hot touch' 'spread touch');;
  *) echo "usage: $0 [primary|early-close]" >&2; exit 2;;
esac
for run in 1 2; do
  for arm in "${arms[@]}"; do
    read -r shape pin <<< "$arm"
    tag="$shape-$pin-$run"
    out=$(mktemp -d "${TMPDIR:-/tmp}/rdf4j-heap-data.XXXXXX")
    if timeout 45s "$JAVA_HOME/bin/java" --enable-native-access=ALL-UNNAMED -Xms1g -Xmx1g -XX:+UseG1GC -XX:ActiveProcessorCount=4 -Xlog:gc:file="$tag-gc.log" -cp "classes:$RDF4J_CP" org.eclipse.rdf4j.sail.lmdb.HeapRetentionControl "$shape" "$pin" 16000 "$out" > "$tag.log" 2>&1; then
      rm -rf -- "$out"
    else
      echo "Failed; see $tag.log and $out" >&2
      exit 1
    fi
  done
done

#!/usr/bin/env python3
"""Compare every recorded module, class, JMH metadata file, and generated source exactly."""

import argparse
import json
from pathlib import Path, PurePosixPath
import re
import sys


HASH = re.compile(r"[0-9a-f]{64}\Z")
CATEGORIES = ("classes", "source_classes", "generated_classes", "metadata", "other_entries", "generated_sources")


def checked_hash(value, location):
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise ValueError(f"Invalid SHA-256 at {location}")


def validate_inventory(value, label):
    if not isinstance(value, dict) or set(value) != {"modules", "total_classes", "total_generated_sources"}:
        raise ValueError(f"Unexpected inventory schema in {label}")
    modules = value["modules"]
    if not isinstance(modules, dict):
        raise ValueError(f"modules must be an object in {label}")
    classes = generated = 0
    for module, data in modules.items():
        if not isinstance(module, str) or not isinstance(data, dict) or set(data) != {"entries", "generated_sources", "classes"}:
            raise ValueError(f"Unexpected module record in {label}: {module!r}")
        if not isinstance(data["entries"], dict) or not isinstance(data["generated_sources"], dict):
            raise ValueError(f"Invalid entry/source map in {label}: {module}")
        for name, entry in data["entries"].items():
            if not isinstance(name, str) or not isinstance(entry, dict) or set(entry) != {"bytes", "sha256"}:
                raise ValueError(f"Invalid file record in {label}: {module}/{name}")
            if type(entry["bytes"]) is not int or entry["bytes"] < 0:
                raise ValueError(f"Invalid byte count in {label}: {module}/{name}")
            checked_hash(entry["sha256"], f"{label}:{module}/{name}")
        actual_classes = sum(name.endswith(".class") for name in data["entries"])
        if type(data["classes"]) is not int or data["classes"] != actual_classes:
            raise ValueError(f"Class count does not match entries in {label}: {module}")
        for name, digest in data["generated_sources"].items():
            if not isinstance(name, str) or not name.endswith(".java"):
                raise ValueError(f"Invalid generated-source name in {label}: {module}/{name}")
            checked_hash(digest, f"{label}:{module}/{name}")
        classes += actual_classes
        generated += len(data["generated_sources"])
    if type(value["total_classes"]) is not int or value["total_classes"] != classes:
        raise ValueError(f"Total class count does not match modules in {label}")
    if type(value["total_generated_sources"]) is not int or value["total_generated_sources"] != generated:
        raise ValueError(f"Total generated-source count does not match modules in {label}")


def categorize(data):
    data = data or {"entries": {}, "generated_sources": {}}
    groups = {name: {} for name in CATEGORIES}
    generated_stems = {name[:-5] for name in data["generated_sources"]}
    for name, entry in data["entries"].items():
        if name.endswith(".class"):
            groups["classes"][name] = entry
            stem = name[:-6]
            outer = stem.split("$", 1)[0]
            category = "generated_classes" if stem in generated_stems or outer in generated_stems else "source_classes"
        elif PurePosixPath(name).name in {"BenchmarkList", "CompilerHints"}:
            category = "metadata"
        else:
            category = "other_entries"
        groups[category][name] = entry
    groups["generated_sources"] = {name: {"sha256": digest} for name, digest in data["generated_sources"].items()}
    return groups


def difference(old, new):
    common = old.keys() & new.keys()
    changed = [name for name in sorted(common) if old[name] != new[name]]
    return {
        "baseline_count": len(old),
        "candidate_count": len(new),
        "unchanged_count": len(common) - len(changed),
        "missing": sorted(old.keys() - new.keys()),
        "added": sorted(new.keys() - old.keys()),
        "changed": [{"path": name, "baseline": old[name], "candidate": new[name]} for name in changed],
    }


def compare(baseline, candidate):
    validate_inventory(baseline, "baseline")
    validate_inventory(candidate, "candidate")
    old_modules, new_modules = baseline["modules"], candidate["modules"]
    totals = {side: {"modules": len(data), **{kind: 0 for kind in CATEGORIES}}
              for side, data in (("baseline", old_modules), ("candidate", new_modules))}
    change_counts = {kind: {"missing": 0, "added": 0, "changed": 0} for kind in CATEGORIES}
    modules = {}
    changed_modules = []
    for name in sorted(old_modules.keys() | new_modules.keys()):
        old = categorize(old_modules.get(name))
        new = categorize(new_modules.get(name))
        changes = {kind: difference(old[kind], new[kind]) for kind in CATEGORIES}
        equal = name in old_modules and name in new_modules
        for kind in CATEGORIES:
            totals["baseline"][kind] += len(old[kind])
            totals["candidate"][kind] += len(new[kind])
            for action in ("missing", "added", "changed"):
                amount = len(changes[kind][action])
                change_counts[kind][action] += amount
                if amount:
                    equal = False
        if not equal:
            changed_modules.append(name)
        modules[name] = {
            "present_in_baseline": name in old_modules,
            "present_in_candidate": name in new_modules,
            "equal": equal,
            "categories": changes,
        }
    return {
        "schema_version": 1,
        "equal": not changed_modules,
        "totals": totals,
        "missing_modules": sorted(old_modules.keys() - new_modules.keys()),
        "added_modules": sorted(new_modules.keys() - old_modules.keys()),
        "changed_modules": changed_modules,
        "change_counts": change_counts,
        "modules": modules,
        "comparison": "Exact SHA-256 and recorded byte counts; no bytecode, metadata, or source normalization.",
        "classification": "source_classes are class files not attributable by filename (including $ inner classes) to a listed generated Java file; all classes are also compared independently of this classification.",
        "coverage": [
            "Compares the union of every module present in the two inventories, including missing or added modules.",
            "The current producer records target/test-classes .class files and files named BenchmarkList or CompilerHints.",
            "The current producer records generated Java only under target/generated-test-sources/test-annotations.",
            "Arbitrary test resources, other generated-source directories, and absent/empty module output trees are not established by these inventories.",
            "Inventory equality is output evidence; build logs must separately establish successful current compilation.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = compare(json.loads(args.baseline.read_text()), json.loads(args.candidate.read_text()))
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError, TypeError) as error:
        print(f"Invalid test-output evidence: {error}", file=sys.stderr)
        return 2
    print(json.dumps({key: result[key] for key in (
        "equal", "totals", "missing_modules", "added_modules", "changed_modules", "change_counts"
    )}, indent=2))
    print(f"Detailed report: {args.output}")
    return 0 if result["equal"] else 1


if __name__ == "__main__":
    sys.exit(main())

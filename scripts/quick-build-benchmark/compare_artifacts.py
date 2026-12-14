#!/usr/bin/env python3
"""Compare receipt-backed artifact inventories with an explicit reviewed POM allow-list."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from artifact_poms import pom_diff

EMBEDDED = re.compile(r"(?:^|/)META-INF/maven/org\.eclipse\.rdf4j/([^/]+)/pom\.xml\Z")

def validate(value, label):
    if value.get("schema_version") != 2 or not value.get("complete"):
        raise ValueError(f"{label} requires a complete version-2 inventory captured after its successful build")
    if not value.get("receipt", {}).get("complete"):
        raise ValueError(f"{label} has incomplete installation receipts")
    if set(value["receipt"].get("receipts", {})) != set(value["artifacts"]):
        raise ValueError(f"{label} receipt and artifact sets differ")
    for name, item in value["artifacts"].items():
        if name not in value["receipt"].get("receipts", {}):
            raise ValueError(f"{label} lacks a receipt for {name}")
        receipt = value["receipt"]["receipts"][name]
        if receipt.get("sha256") != item.get("sha256") or receipt.get("destination") != name:
            raise ValueError(f"{label} receipt does not match its artifact hash/path: {name}")
        if type(item.get("bytes")) is not int or item["bytes"] < 0:
            raise ValueError(f"{label} has an invalid artifact byte count: {name}")
        if ("digest" in item) == ("pom_ref" in item):
            raise ValueError(f"{label} requires exactly one archive or POM record for {name}")
        if "digest" in item:
            calculated = hashlib.sha256(json.dumps(item["entries"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            if item.get("reactor_owned") is not True or calculated != item["digest"]:
                raise ValueError(f"{label} archive digest/ownership is inconsistent: {name}")
        elif item["pom_ref"] != item["sha256"]:
            raise ValueError(f"{label} POM reference and raw artifact hash differ: {name}")
        references = list(item.get("embedded_poms", {}).values())
        if "pom_ref" in item:
            references.append(item["pom_ref"])
        if any(reference not in value["poms"] for reference in references):
            raise ValueError(f"{label} lacks a structural POM record for {name}")
        if any(value["poms"][reference].get("sha256") != reference for reference in references):
            raise ValueError(f"{label} structural POM record hash is inconsistent for {name}")

def compare(baseline, candidate, allowed_poms):
    validate(baseline, "baseline")
    validate(candidate, "candidate")
    if baseline.get("normalization") != candidate.get("normalization"):
        raise ValueError("Baseline and candidate use different normalization rules")
    old, new = baseline["artifacts"], candidate["artifacts"]
    common = sorted(old.keys() & new.keys())
    archive_mismatches, pom_changes, raw_changed_archives, size_changes = [], [], [], []
    for name in common:
        a, b = old[name], new[name]
        if "digest" in a or "digest" in b:
            if a.get("digest") != b.get("digest"):
                ae, be = a.get("entries", {}), b.get("entries", {})
                archive_mismatches.append({"artifact": name,
                    "removed_entries": sorted(ae.keys() - be.keys()), "added_entries": sorted(be.keys() - ae.keys()),
                    "changed_entries": [entry for entry in sorted(ae.keys() & be.keys()) if ae[entry] != be[entry]]})
            if a["sha256"] != b["sha256"]:
                raw_changed_archives.append(name)
        if a["bytes"] != b["bytes"]:
            size_changes.append({"artifact": name, "before_bytes": a["bytes"], "after_bytes": b["bytes"],
                                 "change_percent": 100 * (b["bytes"] / a["bytes"] - 1) if a["bytes"] else None})
        pairs = []
        if "pom_ref" in a or "pom_ref" in b:
            coordinate = "org.eclipse.rdf4j:" + name.split("/", 1)[0]
            pairs.append((None, coordinate, a.get("pom_ref"), b.get("pom_ref")))
        ap, bp = a.get("embedded_poms", {}), b.get("embedded_poms", {})
        for path in sorted(ap.keys() | bp.keys()):
            match = EMBEDDED.search(path)
            if not match:
                raise ValueError(f"Invalid embedded POM path in inventory: {name}!/{path}")
            pairs.append((path, "org.eclipse.rdf4j:" + match.group(1), ap.get(path), bp.get(path)))
        for path, coordinate, before, after in pairs:
            if before == after:
                continue
            permitted = before is not None and after is not None and coordinate in allowed_poms
            pom_changes.append({"artifact": name, "embedded_path": path, "coordinate": coordinate,
                "baseline_sha256": before, "candidate_sha256": after, "allowed": permitted,
                "structural_diff": pom_diff(baseline["poms"][before], candidate["poms"][after])
                                   if before is not None and after is not None else None})
    removed, added = sorted(old.keys() - new.keys()), sorted(new.keys() - old.keys())
    unexpected_poms = [change for change in pom_changes if not change["allowed"]]
    return {"schema_version": 2,
        "equal_under_reviewed_normalization": not (removed or added or archive_mismatches or unexpected_poms),
        "baseline_artifacts": len(old), "candidate_artifacts": len(new),
        "removed_artifacts": removed, "added_artifacts": added,
        "compared_archives": sum("digest" in old[name] for name in common),
        "archive_mismatches": archive_mismatches, "raw_changed_archives": raw_changed_archives,
        "allowed_pom_coordinates": sorted(allowed_poms), "pom_changes": pom_changes,
        "unexpected_pom_changes": unexpected_poms, "size_changes": size_changes,
        "receipts": {side: {key: inventory["receipt"].get(key) for key in
                            ("complete", "log_sha256", "log_mtime_ns", "captured_ns")}
                     for side, inventory in (("baseline", baseline), ("candidate", candidate))},
        "normalization": baseline.get("normalization", []),
        "review_note": "Allow-listed POM differences are displayed structurally and still require review against the intended source patch. Installation receipts must be captured immediately after each authoritative build."}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-pom", action="append", default=[], metavar="org.eclipse.rdf4j:ARTIFACT_ID")
    args = parser.parse_args()
    try:
        allowed = set(args.allow_pom)
        if any(not value.startswith("org.eclipse.rdf4j:") or value.count(":") != 1 for value in allowed):
            raise ValueError("--allow-pom requires an explicit org.eclipse.rdf4j:artifactId coordinate")
        result = compare(json.loads(args.baseline.read_text()), json.loads(args.candidate.read_text()), allowed)
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Invalid artifact evidence: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"equal_under_reviewed_normalization": result["equal_under_reviewed_normalization"],
        "baseline_artifacts": result["baseline_artifacts"], "candidate_artifacts": result["candidate_artifacts"],
        "removed_artifacts": result["removed_artifacts"], "added_artifacts": result["added_artifacts"],
        "archive_mismatches": len(result["archive_mismatches"]), "changed_pom_occurrences": len(result["pom_changes"]),
        "unexpected_pom_occurrences": len(result["unexpected_pom_changes"]),
        "raw_changed_archives": len(result["raw_changed_archives"]), "report": str(args.output)}, indent=2))
    return 0 if result["equal_under_reviewed_normalization"] else 1

if __name__ == "__main__":
    sys.exit(main())

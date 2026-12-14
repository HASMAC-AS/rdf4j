#!/usr/bin/env python3
"""Summarize only the pinned six-run RDF4J CI benchmark; stdlib only."""

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path
from statistics import fmean

LABELS = (
    "candidate-a", "packaging-a", "baseline-a",
    "baseline-b", "packaging-b", "candidate-b",
)
PREFIXES = {"baseline": "7d999417", "packaging": "0ceb0107", "candidate": "08da7be2"}
VARIANTS = ("baseline", "packaging", "candidate")
METRICS = (
    "elapsed_seconds", "cpu_user_seconds", "cpu_system_seconds",
    "cpu_total_seconds", "max_rss_kib",
)
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    raw = path.read_bytes()
    value = json.loads(raw)
    require(isinstance(value, dict), f"{path.name}: expected a JSON object")
    return value, hashlib.sha256(raw).hexdigest()


def controls_check(c):
    require(isinstance(c, dict), "manifest controls must be an object")
    require(isinstance(c.get("host_id"), str) and c["host_id"].strip(),
            "missing host/job identity")
    require(c.get("heap") == "2g" and type(c.get("processors")) is int
            and c["processors"] == 4, "expected 2g heap and 4 active processors")
    require(c.get("serial") is True and c.get("offline") is True,
            "expected serial, offline builds")
    java = c.get("java_version", "")
    maven = c.get("maven_version", "")
    require(isinstance(java, str) and re.search(r"\b25\.0\.5\+8\b", java),
            "expected Java build 25.0.5+8")
    require(isinstance(maven, str) and
            re.search(r"\bApache Maven 3\.9\.16\b", ANSI.sub("", maven)),
            "expected Maven 3.9.16")
    cache = c.get("cache")
    require(isinstance(cache, str) and Path(cache).is_absolute(),
            "missing absolute shared warm-cache repository path")
    command = c.get("command")
    require(isinstance(command, list) and len(command) == 8
            and isinstance(command[0], str) and Path(command[0]).is_absolute(),
            "invalid Maven command")
    require(command[1:] == [
        "-o", "-B", "-ntp", f"-Dmaven.repo.local={cache}", "clean", "install", "-Pquick"
    ], "unexpected command: require serial offline clean install -Pquick")


def metric(record, key, positive=False, integer=False):
    value = record.get(key)
    valid = type(value) in (int, float) and math.isfinite(value)
    require(valid and (value > 0 if positive else value >= 0),
            f"{record['label']}: invalid {key}")
    if integer:
        require(type(value) is int, f"{record['label']}: {key} must be integer KiB")
    return value


def summarize(directory):
    manifest, manifest_sha = read_json(directory / "manifest.json")
    require(manifest.get("labels") == list(LABELS), "wrong or incomplete six-run order")
    revisions = manifest.get("revisions")
    require(isinstance(revisions, dict) and set(revisions) == set(VARIANTS),
            "expected exactly baseline, packaging, candidate revisions")
    for variant, prefix in PREFIXES.items():
        revision = revisions[variant]
        require(isinstance(revision, str) and
                re.fullmatch(r"[0-9a-f]{40}", revision) and revision.startswith(prefix),
                f"unexpected pinned {variant} revision")
    controls = manifest.get("controls")
    controls_check(controls)
    runs = []
    previous_finished = None
    inputs = {"manifest.json": manifest_sha}
    for ordinal, label in enumerate(LABELS, 1):
        record_path = directory / label / "run.json"
        record, digest = read_json(record_path)
        inputs[f"{label}/run.json"] = digest
        variant = label.rsplit("-", 1)[0]
        require(record.get("label") == label and record.get("variant") == variant,
                f"{label}: mismatched label or variant")
        require(record.get("revision") == revisions[variant],
                f"{label}: wrong source revision")
        require(type(record.get("exit_code")) is int and record["exit_code"] == 0,
                f"{label}: unsuccessful invocation")
        require(record.get("source_stable") is True, f"{label}: source was not stable")
        require(record.get("controls") == controls, f"{label}: controls differ")
        require(record.get("actual_command") == controls["command"],
                f"{label}: actual command differs from controls")
        provenance = {"head": revisions[variant], "tracked_status": ""}
        require(record.get("source_before") == provenance
                and record.get("source_after") == provenance,
                f"{label}: missing or dirty source provenance")
        started = datetime.fromisoformat(record["started_at"])
        finished = datetime.fromisoformat(record["finished_at"])
        require(started.tzinfo is not None and finished.tzinfo is not None
                and finished > started, f"{label}: invalid run timestamps")
        require(previous_finished is None or started >= previous_finished,
                f"{label}: runs overlap or chronology differs from the manifest")
        previous_finished = finished
        for flag in ("contended", "excluded", "invalidated"):
            require(record.get(flag) is not True, f"{label}: marked {flag}")
        require(record.get("valid") is not False, f"{label}: marked invalid")
        raw_log = (directory / label / "build.log").read_bytes()
        inputs[f"{label}/build.log"] = hashlib.sha256(raw_log).hexdigest()
        log = ANSI.sub("", raw_log.decode("utf-8", errors="replace"))
        require(log.count("BUILD SUCCESS") == 1 and "BUILD FAILURE" not in log,
                f"{label}: log does not contain exactly one successful build")
        require("MultiThreadedBuilder" not in log and "Using the MultiThreadedBuilder"
                not in log, f"{label}: parallel reactor detected")
        row = {"order": ordinal, "label": label, "variant": variant,
               "revision": record["revision"], "started_at": record["started_at"],
               "finished_at": record["finished_at"]}
        row["elapsed_seconds"] = metric(record, "elapsed_seconds", positive=True)
        row["cpu_user_seconds"] = metric(record, "cpu_user_seconds")
        row["cpu_system_seconds"] = metric(record, "cpu_system_seconds")
        row["cpu_total_seconds"] = row["cpu_user_seconds"] + row["cpu_system_seconds"]
        require(row["cpu_total_seconds"] > 0, f"{label}: missing CPU accounting")
        row["max_rss_kib"] = metric(record, "max_rss_kib", positive=True, integer=True)
        row["max_rss_mib"] = row["max_rss_kib"] / 1024
        row["max_rss_gib"] = row["max_rss_kib"] / (1024 * 1024)
        runs.append(row)
    groups = {}
    for variant in VARIANTS:
        subset = [r for r in runs if r["variant"] == variant]
        groups[variant] = {
            "n": len(subset),
            "revision": revisions[variant],
            "metrics": {
                key: {"mean": fmean(r[key] for r in subset),
                      "min": min(r[key] for r in subset),
                      "max": max(r[key] for r in subset)}
                for key in METRICS
            },
        }
    comparisons = {}
    by_label = {r["label"]: r for r in runs}
    for name, older, newer in (
        ("packaging_vs_baseline", "baseline", "packaging"),
        ("gc_incremental_vs_packaging", "packaging", "candidate"),
        ("combined_vs_baseline", "baseline", "candidate"),
    ):
        old, new = groups[older]["metrics"], groups[newer]["metrics"]
        wall_old, wall_new = old["elapsed_seconds"]["mean"], new["elapsed_seconds"]["mean"]
        cpu_old, cpu_new = old["cpu_total_seconds"]["mean"], new["cpu_total_seconds"]["mean"]
        rss_old, rss_new = old["max_rss_kib"]["mean"], new["max_rss_kib"]["mean"]
        pairs = []
        for repeat in ("a", "b"):
            a, b = by_label[f"{older}-{repeat}"], by_label[f"{newer}-{repeat}"]
            pairs.append({
                "repeat": repeat,
                "elapsed_seconds_saved": a["elapsed_seconds"] - b["elapsed_seconds"],
                "elapsed_reduction_percent":
                    100 * (1 - b["elapsed_seconds"] / a["elapsed_seconds"]),
            })
        comparisons[name] = {
            "from_variant": older, "to_variant": newer,
            "elapsed_seconds_saved": wall_old - wall_new,
            "elapsed_reduction_percent": 100 * (1 - wall_new / wall_old),
            "speedup_ratio": wall_old / wall_new,
            "cpu_seconds_saved": cpu_old - cpu_new,
            "cpu_reduction_percent": 100 * (1 - cpu_new / cpu_old),
            "mean_peak_rss_kib_change": rss_new - rss_old,
            "mean_peak_rss_percent_change": 100 * (rss_new / rss_old - 1),
            "both_matched_pairs_faster": all(p["elapsed_seconds_saved"] > 0 for p in pairs),
            "elapsed_ranges_do_not_overlap":
                new["elapsed_seconds"]["max"] < old["elapsed_seconds"]["min"],
            "pairs": pairs,
        }
    return {
        "schema_version": 1,
        "order": list(LABELS),
        "controls": controls,
        "units": {
            "wall_and_cpu": "seconds",
            "max_rss_kib": "KiB (1024 bytes), Linux RUSAGE_CHILDREN largest waited-child peak; not aggregate tree memory",
            "mib": "1024 KiB",
            "gib": "1048576 KiB",
        },
        "runs": runs, "variants": groups, "comparisons": comparisons,
        "input_sha256": inputs,
        "notes": [
            "Only the six pinned, successful, source-stable runs are included.",
            "The matrix uses one CI job, a shared warmed dependency repository, offline Maven, "
            "a 2 GiB maximum Maven heap, and ActiveProcessorCount=4; this is not a host CPU quota.",
            "Each variant has two observations. Means and ranges are descriptive, "
            "not a statistical significance claim.",
            "CPU is RUSAGE_CHILDREN user plus system time, excluding the initial provenance calls. "
            "Peak RSS is Linux RUSAGE_CHILDREN's largest waited-child peak in a fresh wrapper "
            "per build, not aggregate simultaneous memory across processes.",
            "The GC comparison uses packaging-only as its control. Positive RSS change means more memory.",
            "Source stability and timing controls do not replace the separate test-output "
            "and installed-artifact comparison gates.",
        ],
    }


def markdown(summary):
    lines = [
        "# RDF4J quick-build CI benchmark",
        "",
        "Six serial, offline clean installs on one CI job; Java 25.0.5+8, Maven 3.9.16, "
        "2 GiB maximum Maven heap, and ActiveProcessorCount=4. The dependency repository was warmed.",
        "",
        "## Timed runs",
        "",
        "| Order | Run | Wall (s) | User CPU (s) | System CPU (s) | Total CPU (s) | Peak RSS (KiB) | Peak RSS (GiB) |",
        "|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in summary["runs"]:
        lines.append(
            f"| {r['order']} | {r['label']} | {r['elapsed_seconds']:.3f} | "
            f"{r['cpu_user_seconds']:.3f} | {r['cpu_system_seconds']:.3f} | "
            f"{r['cpu_total_seconds']:.3f} | {r['max_rss_kib']} | {r['max_rss_gib']:.3f} |"
        )
    lines += [
        "", "## Means and ranges", "",
        "| Variant | Wall mean [min, max] (s) | CPU mean [min, max] (s) | Process peak RSS mean [min, max] (KiB) |",
        "|---|---:|---:|---:|",
    ]
    for variant in VARIANTS:
        m = summary["variants"][variant]["metrics"]
        cells = [
            f"{m[k]['mean']:.3f} [{m[k]['min']:.3f}, {m[k]['max']:.3f}]"
            for k in ("elapsed_seconds", "cpu_total_seconds", "max_rss_kib")
        ]
        lines.append(f"| {variant} | " + " | ".join(cells) + " |")
    lines += [
        "", "## Effects", "",
        "| Change | Wall saved (s) | Wall reduction | Speedup | CPU saved (s) | Mean peak RSS change (KiB) | A and B both faster |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for name, title in (
        ("packaging_vs_baseline", "Packaging vs baseline"),
        ("gc_incremental_vs_packaging", "GC added to packaging"),
        ("combined_vs_baseline", "Combined vs baseline"),
    ):
        c = summary["comparisons"][name]
        lines.append(
            f"| {title} | {c['elapsed_seconds_saved']:+.3f} | "
            f"{c['elapsed_reduction_percent']:+.2f}% | {c['speedup_ratio']:.3f}× | "
            f"{c['cpu_seconds_saved']:+.3f} | {c['mean_peak_rss_kib_change']:+.1f} | "
            f"{'Yes' if c['both_matched_pairs_faster'] else 'No'} |"
        )
    lines += ["", "## Revisions", ""]
    for variant in VARIANTS:
        lines.append(f"- {variant}: `{summary['variants'][variant]['revision']}`")
    lines += ["", "## Interpretation", ""]
    lines += [f"- {note}" for note in summary["notes"]]
    lines += [
        "- RSS units are binary: 1 KiB = 1024 bytes; 1 GiB = 1048576 KiB. "
        "CPU is user plus system time and can exceed wall time.",
        "- Negative savings indicate a regression. GC adoption should consider its incremental "
        "wall/CPU benefit and memory cost, rather than the combined packaging improvement.",
        "", "The JSON retains exact recorded metrics, per-metric means/ranges, matched A/B "
        "comparisons, common controls, and SHA-256 hashes of all inputs.", "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_dir", type=Path)
    args = parser.parse_args()
    try:
        result = summarize(args.evidence_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Benchmark summary rejected: {exc}", file=sys.stderr)
        return 1
    (args.evidence_dir / "summary.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (args.evidence_dir / "summary.md").write_text(markdown(result), encoding="utf-8")
    print("Validated all six runs; wrote summary.json and summary.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


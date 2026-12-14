"""Bind a completed clean/install log to the artifacts still present at capture.

Capture immediately after the build, before another build or source edit. File
timestamps reject later changes; they cannot reconstruct historical provenance.
This module emits relative paths and hashes, never raw Maven log contents.
"""

from __future__ import annotations

import hashlib
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path


_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_INFO = re.compile(r"\[INFO\]\s?(.*)$")
_CLEAN = re.compile(
    r"^--- (?:[^\s:]+:)?(?:maven-clean-plugin|clean):[^\s:]+:clean"
    r"\s+\([^)]*\)\s+@\s+([^\s]+)\s+---$"
)
_REDUCED_POM = re.compile(r"(?:dependency-reduced-pom(?:-[A-Za-z0-9]+)?\.xml|drp-[A-Za-z0-9]+\.pom)$")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}$")
_ARTIFACT_ID = re.compile(r"[A-Za-z0-9_.-]+$")
# The log and artifacts are on this host: exact nanosecond ordering is available.
# Do not permit an undocumented grace interval to bless a later overwrite.
TIMESTAMP_TOLERANCE_NS = 0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _stamp(path: Path) -> tuple[int, int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _relative(path: Path, base: Path) -> str | None:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return None


def _module_id(pom: Path) -> str:
    project = ET.parse(pom).getroot()
    for child in project:
        if child.tag.rsplit("}", 1)[-1] == "artifactId":
            value = (child.text or "").strip()
            if _ARTIFACT_ID.fullmatch(value):
                return value
    raise ValueError("Module POM has no literal artifactId")


def _install_pair(message: str, group_root: Path) -> tuple[Path, Path, str] | None:
    """Resolve the delimiter against the repository, including paths with spaces."""
    if not message.startswith("Installing "):
        return None
    body = message[len("Installing "):]
    candidates = []
    for delimiter in re.finditer(" to ", body):
        source = Path(body[:delimiter.start()])
        destination = Path(body[delimiter.end():])
        if not source.is_absolute() or not destination.is_absolute():
            continue
        destination = destination.resolve()
        key = _relative(destination, group_root)
        if key is not None:
            candidates.append((source.resolve(), destination, key))
    return candidates[0] if len(candidates) == 1 else None


def verify_receipts(
    root: Path,
    repository_group_root: Path,
    install_log: Path,
    artifacts: dict[str, dict],
) -> dict:
    """Verify each inventory artifact against one successful clean/install run.

    ``artifacts`` keys are POSIX paths relative to the repository's
    ``org/eclipse/rdf4j`` directory, and each value supplies ``sha256``.
    Binary artifacts must originate in their owning module's target directory.
    POM sources are recorded separately, including Shade's generated root POMs.
    A missing receipt or any validation error makes the result incomplete.
    """
    result = {
        "complete": False,
        "errors": [],
        "receipts": {},
        "log_sha256": None,
        "log_mtime_ns": None,
        "captured_ns": time.time_ns(),
        "timestamp_tolerance_ns": TIMESTAMP_TOLERANCE_NS,
    }
    errors = result["errors"]
    root = Path(root).resolve()
    group_root = Path(repository_group_root).resolve()
    log = Path(install_log)
    try:
        before = _stamp(log)
        raw = log.read_bytes()
        after = _stamp(log)
    except OSError as error:
        errors.append(f"Install log cannot be read ({type(error).__name__}).")
        return result
    result["log_sha256"] = hashlib.sha256(raw).hexdigest()
    result["log_mtime_ns"] = before[3]
    if before != after:
        errors.append("Install log changed while being read.")
        return result

    scans = []
    successes = []
    failures = []
    finished = []
    clean_lines: dict[str, list[int]] = {}
    installs: dict[str, list[tuple[int, Path, Path]]] = {}
    for line_number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
        info = _INFO.search(_ANSI.sub("", line))
        if info is None:
            continue
        message = info.group(1).strip()
        if message == "Scanning for projects...":
            scans.append(line_number)
        elif message == "BUILD SUCCESS":
            successes.append(line_number)
        elif message == "BUILD FAILURE":
            failures.append(line_number)
        elif message.startswith("Finished at:"):
            finished.append(line_number)
        clean = _CLEAN.fullmatch(message)
        if clean:
            clean_lines.setdefault(clean.group(1), []).append(line_number)
        pair = _install_pair(message, group_root)
        if pair:
            source, destination, key = pair
            installs.setdefault(key, []).append((line_number, source, destination))

    if len(scans) != 1 or len(successes) != 1 or failures:
        errors.append("Log must contain exactly one Maven invocation ending in BUILD SUCCESS, with no BUILD FAILURE.")
        return result
    success = successes[0]
    if scans[0] >= success or not any(line > success for line in finished):
        errors.append("Log does not contain the completed successful Maven footer.")
        return result
    if any(line <= scans[0] or line >= success for entries in installs.values() for line, _, _ in entries):
        errors.append("Log contains installation records outside the successful invocation.")
        return result
    if any(line <= scans[0] or line >= success for lines in clean_lines.values() for line in lines):
        errors.append("Log contains clean goals outside the successful invocation.")
        return result
    if not artifacts:
        errors.append("Artifact inventory is empty.")
        return result

    module_ids: dict[Path, str] = {}
    deadline = result["log_mtime_ns"] + TIMESTAMP_TOLERANCE_NS
    for key, artifact in sorted(artifacts.items()):
        # Never echo an unchecked absolute path or traversal component in errors.
        parts = key.split("/") if isinstance(key, str) else []
        if len(parts) < 3 or any(part in {"", ".", ".."} for part in parts) or "\\" in key:
            errors.append("Inventory contains an invalid relative artifact path.")
            continue
        label = key
        expected = artifact.get("sha256") if isinstance(artifact, dict) else None
        if not isinstance(expected, str) or not _SHA256.fullmatch(expected):
            errors.append(f"{label}: inventory SHA-256 is missing or invalid.")
            continue
        records = installs.get(key, [])
        if len(records) != 1:
            errors.append(f"{label}: expected exactly one matching install record; found {len(records)}.")
            continue
        line, source, destination = records[0]
        if destination != (group_root / key).resolve():
            errors.append(f"{label}: installation destination does not match the inventory path.")
            continue
        source_relative = _relative(source, root)
        if source_relative is None:
            errors.append(f"{label}: installation source is outside the checkout.")
            continue
        extension = destination.suffix.lower()
        if extension in {".jar", ".war", ".zip"}:
            source_parts = Path(source_relative).parts
            if "target" not in source_parts:
                errors.append(f"{label}: binary source is not a module target output.")
                continue
            target_index = source_parts.index("target")
            module = root.joinpath(*source_parts[:target_index])
            if source == module / "target":
                errors.append(f"{label}: binary source is not a file below the module target.")
                continue
            source_kind = "module_target_output"
        elif extension == ".pom":
            module = source.parent
            if source.name == "pom.xml":
                source_kind = "module_pom"
            elif _REDUCED_POM.fullmatch(source.name):
                source_kind = "generated_module_pom"
            else:
                errors.append(f"{label}: unsupported POM installation source.")
                continue
        else:
            errors.append(f"{label}: unsupported installed artifact type.")
            continue
        try:
            if module not in module_ids:
                module_ids[module] = _module_id(module / "pom.xml")
            artifact_id = module_ids[module]
        except (OSError, ET.ParseError, ValueError) as error:
            errors.append(f"{label}: owning module POM cannot be verified ({type(error).__name__}).")
            continue
        if artifact_id != parts[0]:
            errors.append(f"{label}: source module artifactId differs from the repository artifactId.")
            continue
        preceding_clean = [number for number in clean_lines.get(artifact_id, []) if number < line]
        if len(preceding_clean) != 1:
            errors.append(f"{label}: expected one owning-module clean goal before installation.")
            continue
        try:
            source_before = _stamp(source)
            installed_before = _stamp(destination)
            if any(stamp[index] > deadline for stamp in (source_before, installed_before) for index in (3, 4)):
                errors.append(f"{label}: source or installed artifact changed after the successful build log.")
                continue
            source_hash = _sha256(source)
            installed_hash = _sha256(destination)
            if source_before != _stamp(source) or installed_before != _stamp(destination):
                errors.append(f"{label}: source or installed artifact changed during receipt capture.")
                continue
        except OSError as error:
            errors.append(f"{label}: source or installed artifact is unreadable ({type(error).__name__}).")
            continue
        if source_hash != installed_hash or installed_hash != expected.lower():
            errors.append(f"{label}: source, installed, and inventory SHA-256 do not all agree.")
            continue
        result["receipts"][key] = {
            "source": source_relative,
            "destination": key,
            "module": module.relative_to(root).as_posix(),
            "artifact_id": artifact_id,
            "source_kind": source_kind,
            "clean_line": preceding_clean[0],
            "install_line": line,
            "success_line": success,
            "sha256": installed_hash,
            "source_mtime_ns": source_before[3],
            "source_ctime_ns": source_before[4],
            "installed_mtime_ns": installed_before[3],
            "installed_ctime_ns": installed_before[4],
        }
    try:
        if _stamp(log) != before:
            errors.append("Install log changed during receipt capture.")
    except OSError:
        errors.append("Install log became unreadable during receipt capture.")
    result["captured_ns"] = time.time_ns()
    result["complete"] = not errors and len(result["receipts"]) == len(artifacts)
    return result

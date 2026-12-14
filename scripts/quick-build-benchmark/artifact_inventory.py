#!/usr/bin/env python3
"""Inventory installed RDF4J artifacts with receipts from a completed clean-install log."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import sys
import zipfile
from artifact_poms import pom_record
from artifact_receipts import verify_receipts

POM_ENTRY = re.compile(r"(?:^|/)META-INF/maven/([^/]+)/([^/]+)/pom\.xml\Z")
ARCHIVE_SUFFIXES = {".jar", ".war", ".zip"}
VOLATILE_FIELDS = {"implementation-build-date", "bnd-lastmodified"}

def sha(data):
    return hashlib.sha256(data).hexdigest()

def file_sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def normalize_manifest(data):
    output, skipping = [], False
    for line in data.decode("utf-8").replace("\r\n", "\n").splitlines(keepends=True):
        if line.startswith(" "):
            if not skipping:
                output.append(line)
            continue
        name, separator, _ = line.partition(":")
        skipping = bool(separator) and name.casefold() in VOLATILE_FIELDS
        if not skipping:
            output.append(line)
    return "".join(output).encode("utf-8")

class ArchiveInventory:
    def __init__(self, owned_archive_hashes):
        self.owned_archive_hashes = owned_archive_hashes
        self.cache, self.poms = {}, {}

    def remember_pom(self, data):
        digest = sha(data)
        if digest not in self.poms:
            self.poms[digest] = pom_record(data)
        return digest

    def archive(self, data, location):
        raw = sha(data)
        if raw in self.cache:
            return self.cache[raw]
        owned = raw in self.owned_archive_hashes
        entries, embedded_poms, third_party_archives = {}, {}, {}
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            seen = set()
            for info in infos:
                if info.filename in seen:
                    raise ValueError(f"Duplicate ZIP path in {location}: {info.filename}")
                seen.add(info.filename)
            for info in sorted(infos, key=lambda item: item.filename):
                name = info.filename
                body = archive.read(info)
                entry = {"kind": "directory" if info.is_dir() else "file",
                         "mode": info.external_attr >> 16,
                         "dos_attributes": info.external_attr & 0xFFFF,
                         "create_system": info.create_system}
                match = POM_ENTRY.search(name)
                if match and match.group(1) == "org.eclipse.rdf4j":
                    reference = self.remember_pom(body)
                    embedded_poms[name] = reference
                    digest = sha(("rdf4j-embedded-pom:" + match.group(2)).encode())
                    entry["normalization"] = "reviewed-rdf4j-pom"
                elif PurePosixPath(name).suffix.lower() in ARCHIVE_SUFFIXES and body.startswith(b"PK"):
                    nested = self.archive(body, location + "!/" + name)
                    digest = nested["digest"]
                    embedded_poms.update({name + "!/" + path: ref for path, ref in nested["embedded_poms"].items()})
                    third_party_archives.update({name + "!/" + path: ref for path, ref in nested["third_party_archives"].items()})
                    if not nested["reactor_owned"]:
                        third_party_archives[name] = sha(body)
                else:
                    if owned and name.casefold() == "meta-inf/manifest.mf":
                        body = normalize_manifest(body)
                    if owned and PurePosixPath(name).name == "maven-config.properties":
                        # Only this intentional packaging property is normalized; test-skip properties remain exact.
                        body = re.sub(rb"^rdf4j\.skipBenchmarkPackaging=[^\n]*\n", b"", body, flags=re.M)
                    digest = sha(body)
                entry["digest"] = digest
                entries[name] = entry
        semantic = sha(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode())
        value = {"digest": semantic if owned else raw, "entries": entries, "reactor_owned": owned,
                 "class_count": sum(name.endswith(".class") for name in entries),
                 "embedded_poms": embedded_poms, "third_party_archives": third_party_archives}
        self.cache[raw] = value
        return value

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label")
    parser.add_argument("--root", type=Path, default=Path("/tmp/rdf4j-quick-build"))
    parser.add_argument("--repository", type=Path, help="Installed org/eclipse/rdf4j directory")
    parser.add_argument("--version", default="6.2.0-SNAPSHOT")
    parser.add_argument("--install-log", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    repository = args.repository or args.root / ".m2_repo/org/eclipse/rdf4j"
    destination = args.output or Path(__file__).parent / (args.label + "-artifacts.json")
    errors, artifacts = [], {}
    try:
        paths = sorted(path for path in repository.rglob("*")
                       if path.is_file() and path.suffix in ARCHIVE_SUFFIXES | {".pom"}
                       and args.version in path.parts)
        if not paths:
            raise ValueError("No installed artifacts found for the requested version")
        fingerprints = {str(path.relative_to(repository)): {"bytes": path.stat().st_size, "sha256": file_sha(path)}
                        for path in paths}
        owned = {fingerprints[str(path.relative_to(repository))]["sha256"]
                 for path in paths if path.suffix in ARCHIVE_SUFFIXES}
        scanner = ArchiveInventory(owned)
        for path in paths:
            name = str(path.relative_to(repository))
            try:
                data = path.read_bytes()
                item = dict(fingerprints[name])
                if sha(data) != item["sha256"]:
                    raise ValueError("Artifact changed during inventory capture")
                if path.suffix == ".pom":
                    item["pom_ref"] = scanner.remember_pom(data)
                else:
                    item.update(scanner.archive(data, name))
                artifacts[name] = item
            except (OSError, ValueError, zipfile.BadZipFile, UnicodeError) as error:
                errors.append({"artifact": name, "error": str(error)})
        receipt = verify_receipts(args.root, repository, args.install_log, artifacts)
        if not receipt.get("complete"):
            errors.append({"error": "Installation receipt verification failed; see receipt.errors"})
        if len(artifacts) != len(paths):
            errors.append({"error": "Some installed artifacts could not be inventoried"})
        result = {"schema_version": 2, "complete": not errors, "version": args.version,
                  "artifacts": artifacts, "poms": scanner.poms, "receipt": receipt, "errors": errors,
                  "normalization": [
                    "Duplicate ZIP paths are rejected. Directory entries, file bytes, names, UNIX modes, DOS attributes and originating platform are represented.",
                    "ZIP timestamps, compression representation, entry order, archive comments and extra fields are not compared for reactor-owned archives.",
                    "Only archives whose raw SHA matches a currently installed reactor archive receive manifest timestamp normalization; nested third-party archives require exact raw SHA equality.",
                    "Only Implementation-Build-Date and Bnd-LastModified manifest attributes are omitted for reactor-owned archives.",
                    "Embedded org.eclipse.rdf4j POM entry names are retained; raw hashes and sanitized structural models are reviewed separately. Other embedded POMs remain exact.",
                    "Only rdf4j.skipBenchmarkPackaging is omitted from reactor maven-config.properties; maven.test.skip and every other property remain exact."
                  ]}
    except (OSError, ValueError, TypeError) as error:
        result = {"schema_version": 2, "complete": False, "artifacts": artifacts, "errors": [{"error": str(error)}]}
    destination.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"path": str(destination), "complete": result["complete"], "artifacts": len(artifacts),
                      "archives": sum("digest" in item for item in artifacts.values()), "errors": result["errors"]}, indent=2))
    return 0 if result["complete"] else 1

if __name__ == "__main__":
    sys.exit(main())

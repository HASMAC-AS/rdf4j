#!/usr/bin/env python3
"""Validate and run RDF4J's built Server Boot distribution using only the stdlib.

Usage: smoke_distribution.py CHECKOUT_ROOT JAVA [--output-dir DIRECTORY]

The server binds an ephemeral loopback port and uses temporary application data.
The stdout log, application logs, and a JSON result survive temporary extraction.
This script never invokes Maven, changes the checkout, or contacts external URLs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile


MAVEN = {"m": "http://maven.apache.org/POM/4.0.0"}
MAX_HTTP_BYTES = 16 * 1024 * 1024


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256_stream(stream) -> str:
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def resolve(value: str, properties: dict[str, str]) -> str:
    for _ in range(12):
        resolved = re.sub(r"\$\{([^}]+)\}", lambda m: properties.get(m[1], m[0]), value)
        if resolved == value:
            break
        value = resolved
    require("${" not in value, f"Cannot resolve build path: {value}")
    return value


def locate_artifacts(checkout: Path) -> tuple[Path, Path, str]:
    module = checkout / "tools/server-boot"
    project = ET.parse(module / "pom.xml").getroot()
    properties: dict[str, str] = {}
    for pom in (checkout / "pom.xml", checkout / "tools/pom.xml", module / "pom.xml"):
        node = ET.parse(pom).getroot().find("m:properties", MAVEN)
        if node is not None:
            properties.update({child.tag.rsplit("}", 1)[-1]: (child.text or "").strip()
                               for child in node})
    artifact = project.findtext("m:artifactId", namespaces=MAVEN)
    version = (project.findtext("m:version", namespaces=MAVEN)
               or project.findtext("m:parent/m:version", namespaces=MAVEN))
    require(bool(artifact and version), "Server Boot POM lacks artifactId/version")
    properties.update({"project.artifactId": artifact, "project.version": version,
                       "project.basedir": str(module), "basedir": str(module)})
    build_directory = project.findtext("m:build/m:directory", "target", MAVEN)
    target = Path(resolve(build_directory, properties))
    if not target.is_absolute():
        target = module / target
    properties["project.build.directory"] = str(target)
    final_name = resolve(project.findtext("m:build/m:finalName", "${project.artifactId}-${project.version}", MAVEN),
                         properties)
    properties["project.build.finalName"] = final_name
    execution = next((item for item in project.findall("m:build/m:plugins/m:plugin/m:executions/m:execution", MAVEN)
                      if item.findtext("m:id", namespaces=MAVEN) == "server-boot-distribution"), None)
    require(execution is not None, "Cannot find server-boot-distribution execution")
    descriptor_name = execution.findtext("m:configuration/m:descriptors/m:descriptor", namespaces=MAVEN)
    require(bool(descriptor_name), "Distribution execution lacks an assembly descriptor")
    descriptor_path = Path(resolve(descriptor_name, properties))
    if not descriptor_path.is_absolute():
        descriptor_path = module / descriptor_path
    descriptor = ET.parse(descriptor_path).getroot()
    namespace = {"a": descriptor.tag[1:].split("}", 1)[0]}
    assembly_id = descriptor.findtext("a:id", namespaces=namespace)
    require(bool(assembly_id), "Distribution descriptor lacks its ID")
    require(descriptor.findtext("a:includeBaseDirectory", "true", namespace).strip() == "true",
            "Expected a distribution with a base directory")
    base_directory = resolve(descriptor.findtext("a:baseDirectory", final_name, namespace), properties)
    assembly_name = resolve(execution.findtext("m:configuration/m:finalName", final_name, MAVEN), properties)
    archive = target / f"{assembly_name}-{assembly_id}.zip"
    executable = target / f"{final_name}.jar"
    require(archive.is_file(), f"Built distribution ZIP is missing: {archive}")
    require(executable.is_file(), f"Built executable JAR is missing: {executable}")
    require(PurePosixPath(base_directory).parts == (base_directory,),
            f"Unexpected distribution base directory: {base_directory}")
    return archive, executable, base_directory


def safe_extract(archive: zipfile.ZipFile, destination: Path) -> None:
    """Reject unsafe/ambiguous names and symlinks; preserve executable ZIP modes."""
    seen: set[Path] = set()
    entries: list[tuple[zipfile.ZipInfo, Path, int]] = []
    for item in archive.infolist():
        name = item.filename
        relative = PurePosixPath(name)
        require(not relative.is_absolute() and "\\" not in name
                and all(part not in ("", ".", "..") for part in name.rstrip("/").split("/"))
                and ":" not in relative.parts[0], f"Unsafe ZIP entry: {name!r}")
        output = destination.joinpath(*relative.parts)
        require(output.resolve().is_relative_to(destination.resolve()), f"ZIP entry escapes extraction: {name!r}")
        require(output not in seen, f"Duplicate ZIP destination: {name!r}")
        seen.add(output)
        mode = item.external_attr >> 16
        kind = stat.S_IFMT(mode)
        require(kind in (0, stat.S_IFREG, stat.S_IFDIR), f"Unsupported ZIP entry type: {name!r}")
        entries.append((item, output, mode))
    for item, output, mode in entries:
        if item.is_dir():
            output.mkdir(parents=True, exist_ok=True)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as source, output.open("xb") as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
        if mode & 0o777:
            output.chmod(mode & 0o777)


def validate_and_extract(archive: Path, executable: Path, base: str, extraction: Path) -> dict:
    with executable.open("rb") as source:
        executable_hash = sha256_stream(source)
    with zipfile.ZipFile(archive) as distribution:
        jar_entry = f"{base}/lib/{executable.name}"
        required = [f"{base}/bin/rdf4j-server.sh", f"{base}/config/application.properties",
                    f"{base}/config/logback-spring.xml", f"{base}/README.txt", jar_entry]
        for name in required:
            require(name in distribution.namelist(), f"Missing distribution entry: {name}")
            require(distribution.getinfo(name).file_size > 0, f"Empty distribution entry: {name}")
        launcher = distribution.getinfo(required[0])
        launcher_mode = stat.S_IMODE(launcher.external_attr >> 16)
        require(launcher_mode == 0o755, f"Launcher permissions are {oct(launcher_mode)}, expected 0o755")
        with distribution.open(jar_entry) as embedded:
            require(sha256_stream(embedded) == executable_hash,
                    "Distribution contains a different executable JAR from the module output")
        safe_extract(distribution, extraction)
    assets = ["rdf4j/workbench-webapp/scripts/workbenchApp.js",
              "rdf4j/workbench-webapp/scripts/graph-explorer/graph-explorer.mjs",
              "rdf4j/workbench-webapp/styles/graph-explorer.css",
              "rdf4j/workbench-webapp/WEB-INF/web.xml", "rdf4j/server-webapp/WEB-INF/web.xml",
              "org/eclipse/rdf4j/tools/serverboot/Rdf4jServerWorkbenchApplication.class"]
    with zipfile.ZipFile(executable) as boot:
        manifest = boot.read("META-INF/MANIFEST.MF").decode("utf-8").replace("\r\n ", "")
        require("Main-Class: org.springframework.boot.loader." in manifest, "Missing Spring Boot launcher manifest")
        require("Start-Class: org.eclipse.rdf4j.tools.serverboot.Rdf4jServerWorkbenchApplication" in manifest,
                "Unexpected executable Start-Class")
        for asset in assets:
            name = "BOOT-INF/classes/" + asset
            require(name in boot.namelist() and boot.getinfo(name).file_size > 0,
                    f"Missing or empty executable resource: {name}")
        libraries = [name for name in boot.namelist() if name.startswith("BOOT-INF/lib/") and name.endswith(".jar")]
        require(bool(libraries), "Executable JAR has no nested runtime dependencies")
    return {"executable_sha256": executable_hash, "launcher_mode": oct(launcher_mode),
            "distribution_entries_checked": required, "executable_assets_checked": assets,
            "nested_library_count": len(libraries)}


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class WorkbenchRedirects(urllib.request.HTTPRedirectHandler):
    """Follow the Workbench's normal landing navigation without leaving its origin."""

    max_repeats = 2
    max_redirections = 5

    def __init__(self, port: int, history: list[dict]):
        super().__init__()
        self.port = port
        self.history = history

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        destination = urllib.parse.urlsplit(newurl)
        require(destination.scheme == "http" and destination.hostname == "127.0.0.1"
                and destination.port == self.port and destination.username is None
                and destination.password is None,
                f"Refusing Workbench redirect outside its loopback origin: {newurl}")
        require(destination.path.startswith("/rdf4j-workbench/"),
                f"Refusing Workbench redirect outside its application: {newurl}")
        require(len(self.history) < self.max_redirections, "Too many Workbench landing redirects")
        self.history.append({"from": req.full_url, "status": code, "location": headers.get("Location"), "to": newurl})
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.add_header("Accept", "text/html")
            redirected.add_header("Accept-Encoding", "identity")
        return redirected


def allocate_loopback_port() -> int:
    # Release immediately before launching Java. Binding Java to port 0 would
    # require reliable startup logging to discover its port, which RDF4J's
    # application logging reconfiguration does not guarantee.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for_http(process: subprocess.Popen, port: int, timeout: float) -> float:
    start = time.monotonic()
    deadline = start + timeout
    last_probe = "No readiness probe completed"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirects())
    request = urllib.request.Request(f"http://127.0.0.1:{port}/rdf4j-server/protocol",
                                     headers={"Accept": "text/plain", "Accept-Encoding": "identity"})
    while time.monotonic() < deadline:
        require(process.poll() is None, f"Server exited during startup with code {process.returncode}; {last_probe}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            with opener.open(request, timeout=min(1.0, remaining)) as response:
                body = response.read(4096)
                last_probe = f"Protocol endpoint returned HTTP {response.status}, {len(body)} bytes"
                if response.status == 200 and body.strip():
                    require(process.poll() is None, f"Server exited during startup with code {process.returncode}")
                    return time.monotonic() - start
        except urllib.error.HTTPError as error:
            last_probe = f"Protocol endpoint returned HTTP {error.code}: {error.reason}"
            error.close()
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last_probe = f"Protocol endpoint not ready: {error}"
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.1, remaining))
    raise RuntimeError(f"Protocol endpoint on loopback port {port} did not become ready within {timeout:g} seconds; "
                       f"{last_probe}")


def check_http(port: int, timeout: float, results: list[dict]) -> None:
    # Disable inherited proxy settings so even loopback requests cannot leave the machine.
    cookies = http.cookiejar.CookieJar()
    strict_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirects(),
                                                urllib.request.HTTPCookieProcessor(cookies))
    javascript = {"application/javascript", "text/javascript", "application/x-javascript",
                  "application/ecmascript", "text/ecmascript"}
    routes = [("/rdf4j-server/protocol", "text/plain", None),
              ("/rdf4j-server/repositories", "*/*", None),
              ("/rdf4j-workbench/repositories", "text/html", {"text/html"}),
              ("/rdf4j-workbench/scripts/workbenchApp.js", "*/*", javascript),
              ("/rdf4j-workbench/scripts/graph-explorer/graph-explorer.mjs", "*/*", javascript),
              ("/rdf4j-workbench/styles/graph-explorer.css", "*/*", {"text/css"})]
    for route, accept, allowed_types in routes:
        result = {"path": route, "passed": False}
        results.append(result)
        request = urllib.request.Request(f"http://127.0.0.1:{port}{route}",
                                         headers={"Accept": accept, "Accept-Encoding": "identity"})
        opener = strict_opener
        if accept == "text/html":
            # WorkbenchServlet.service redirects this entry point to the selected
            # repository-scoped landing page (normally /NONE/repositories).
            result["redirects"] = []
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                 WorkbenchRedirects(port, result["redirects"]),
                                                 urllib.request.HTTPCookieProcessor(cookies))
        start = time.monotonic()
        try:
            with opener.open(request, timeout=timeout) as response:
                result["status"] = response.status
                result["final_url"] = response.geturl()
                result["content_type"] = response.headers.get_content_type()
                body = response.read(MAX_HTTP_BYTES + 1)
            result["bytes"] = len(body)
            require(result["status"] == 200, f"{route} returned HTTP {result['status']}")
            require(0 < len(body) <= MAX_HTTP_BYTES and bool(body.strip()), f"{route} returned an empty/oversized body")
            if allowed_types:
                require(result["content_type"] in allowed_types,
                        f"{route} has unexpected content type {result['content_type']}")
            if accept == "text/html":
                require(b"workbench" in body.lower(), f"{route} is missing Workbench HTML")
            result["sha256"] = hashlib.sha256(body).hexdigest()
            result["passed"] = True
        except urllib.error.HTTPError as error:
            result["status"] = error.code
            result["error"] = f"HTTP {error.code}: {error.reason}"
            raise RuntimeError(f"{route}: {result['error']}") from error
        except Exception as error:
            result["error"] = str(error)
            raise
        finally:
            if result.get("redirects"):
                result["initial_status"] = result["redirects"][0]["status"]
                result["redirect_behavior"] = "Workbench landing navigation followed within the same loopback origin"
            result["seconds"] = round(time.monotonic() - start, 3)


def stop_process(process: subprocess.Popen | None) -> dict:
    if process is None:
        return {"started": False}
    state = {"started": True, "pid": process.pid, "forced_kill": False}
    if process.poll() is None:
        # The distribution launcher uses exec, so this handle becomes the Java process.
        # Never kill by name or PID discovery: this handle belongs to this smoke run.
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            state["forced_kill"] = True
            process.kill()
            process.wait(timeout=10)
    state["exit_code"] = process.returncode
    return state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout_root", type=Path)
    parser.add_argument("java", type=Path, help="Path to JDK 25+ bin/java")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--startup-timeout", type=float, default=90)
    parser.add_argument("--http-timeout", type=float, default=15)
    args = parser.parse_args()
    if args.startup_timeout <= 0 or args.http_timeout <= 0:
        parser.error("timeouts must be positive")
    checkout, java = args.checkout_root.resolve(), args.java.resolve()
    output = (args.output_dir or Path(tempfile.mkdtemp(prefix="rdf4j-distribution-smoke-results-"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
    result_path, log_path = output / "result.json", output / "server.log"
    require(not result_path.exists() and not log_path.exists(),
            f"Refusing to overwrite existing smoke results in {output}")
    result = {"schema_version": 1, "status": "FAIL", "started_at": dt.datetime.now(dt.timezone.utc).isoformat(),
              "checkout": str(checkout), "java": str(java), "log": str(log_path), "http_checks": []}
    process = None
    exit_code = 1
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="rdf4j-distribution-smoke-") as temporary:
        temporary_root = Path(temporary)
        application_logs = temporary_root / "logs"
        try:
            require(java.is_file() and os.access(java, os.X_OK), f"Java executable is unavailable: {java}")
            archive, executable, base = locate_artifacts(checkout)
            result.update({"distribution": str(archive), "executable": str(executable)})
            extraction = temporary_root / "distribution"
            extraction.mkdir()
            result["archive_checks"] = validate_and_extract(archive, executable, base, extraction)
            distribution = extraction / base
            environment = os.environ.copy()
            for inherited in ("JAVA_OPTS", "RDF4J_JAVA_OPTS"):
                environment.pop(inherited, None)
            environment.update({"JAVA_CMD": str(java), "RDF4J_DATA_DIR": str(temporary_root / "data"),
                                "RDF4J_LOG_DIR": str(application_logs), "RDF4J_JVM_MIN_HEAP": "128m",
                                "RDF4J_JVM_MAX_HEAP": "512m",
                                "RDF4J_LOGGING_CONFIG": str(distribution / "config/logback-spring.xml"),
                                "RDF4J_SPRING_CONFIG": str(distribution / "config/application.properties")})
            port = allocate_loopback_port()
            result["port"] = port
            command = ["bash", str(distribution / "bin/rdf4j-server.sh"), "--server.address=127.0.0.1",
                       f"--server.port={port}", "--management.server.port=-1",
                       "--management.endpoints.enabled-by-default=false", "--management.endpoints.web.exposure.exclude=*",
                       "--logging.level.org.springframework.boot.tomcat=INFO",
                       "--logging.level.org.springframework.boot.web.embedded.tomcat=INFO"]
            with log_path.open("wb") as log:
                process = subprocess.Popen(command, cwd=distribution, env=environment,
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                           start_new_session=True)
                result["pid"] = process.pid
                startup_seconds = wait_for_http(process, port, args.startup_timeout)
                result["startup_seconds"] = round(startup_seconds, 3)
                check_http(port, args.http_timeout, result["http_checks"])
                require(process.poll() is None, "Server exited unexpectedly during the HTTP checks")
            result["status"], exit_code = "PASS", 0
        except KeyboardInterrupt:
            result["error"] = "Validation interrupted"
            exit_code = 130
        except Exception as error:
            result["error"] = f"{type(error).__name__}: {error}"
        finally:
            try:
                result["shutdown"] = stop_process(process)
                if result["shutdown"].get("forced_kill"):
                    result["status"], exit_code = "FAIL", 1
                    result["error"] = "Server required forced termination after the shutdown timeout"
            except Exception as error:
                result["status"], exit_code = "FAIL", 1
                result["shutdown_error"] = f"{type(error).__name__}: {error}"
            if application_logs.exists():
                shutil.copytree(application_logs, output / "application-logs", dirs_exist_ok=True)
            result["seconds"] = round(time.monotonic() - start, 3)
            if result["status"] != "PASS" and log_path.exists():
                with log_path.open("rb") as log:
                    log.seek(max(0, log_path.stat().st_size - 6000))
                    result["log_tail"] = log.read().decode("utf-8", errors="replace")
            result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"{result['status']}: {len([r for r in result['http_checks'] if r['passed']])}/6 HTTP checks; {result_path}")
    if result.get("error"):
        print(result["error"], file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

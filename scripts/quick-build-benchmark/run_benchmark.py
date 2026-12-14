#!/usr/bin/env python3
"""One-host, serial, warm-cache RDF4J benchmark for three immutable revisions."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

HELPERS = Path(__file__).resolve().parent
LABELS = ['candidate-a', 'packaging-a', 'baseline-a', 'baseline-b', 'packaging-b', 'candidate-b']
CHANGED_FILES = {'.mvn/jvm.config', 'README.md', 'pom.xml', 'testsuites/benchmark-common/pom.xml',
                 'testsuites/benchmark/pom.xml', 'tools/runtime-osgi/pom.xml'}
ALLOWED_POMS = ['org.eclipse.rdf4j:rdf4j', 'org.eclipse.rdf4j:rdf4j-benchmark',
                'org.eclipse.rdf4j:rdf4j-benchmark-common', 'org.eclipse.rdf4j:rdf4j-runtime-osgi']
DEPENDENCY_MISS = re.compile(r'Cannot access .+ in offline mode|has not been downloaded from it before|ENOTCACHED', re.I)


def capture(command, cwd=None):
    return subprocess.check_output(command, cwd=cwd, stderr=subprocess.STDOUT, text=True).strip()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')


def run_helper(name, *args):
    subprocess.run([sys.executable, str(HELPERS / name), *map(str, args)], check=True)


def check_reports(root, evidence):
    cases = [('tools/runtime-osgi', 'failsafe-reports', 'JellyBundleIT', 3),
             ('testsuites/benchmark', 'failsafe-reports', 'BenchmarkJarIT', 4),
             ('core/sail/lmdb', 'surefire-reports', 'BenchmarkMetadataSmokeTest', 1)]
    records = []
    destination = evidence / 'test-reports'
    destination.mkdir(exist_ok=True)
    for module, folder, classname, count in cases:
        reports = list((root / module / 'target' / folder).glob(f'TEST-*.{classname}.xml'))
        if len(reports) != 1:
            raise ValueError(f'Expected one fresh report for {classname}, got {len(reports)}')
        suite = ET.parse(reports[0]).getroot()
        result = {key: int(suite.get(key, '0')) for key in ('tests', 'failures', 'errors', 'skipped')}
        if result != {'tests': count, 'failures': 0, 'errors': 0, 'skipped': 0}:
            raise ValueError(f'Unexpected focused-test outcome for {classname}: {result}')
        # Surefire XML embeds system properties (including possible environment
        # details). Preserve only suite outcomes and test cases in uploaded XML.
        properties = suite.find('properties')
        if properties is not None:
            suite.remove(properties)
        ET.ElementTree(suite).write(destination / reports[0].name, encoding='utf-8', xml_declaration=True)
        records.append({'class': classname, **result})
    write_json(evidence / 'focused-tests.json', records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    for variant in ('baseline', 'packaging', 'candidate'):
        parser.add_argument('--' + variant, required=True)
    args = parser.parse_args()
    root, evidence = args.root.resolve(), args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    repository = root / '.m2_repo'
    repository.mkdir(exist_ok=True)
    revisions = {variant: getattr(args, variant) for variant in ('baseline', 'packaging', 'candidate')}
    phase = 'preflight'
    try:
        if HELPERS == root or root in HELPERS.parents:
            raise ValueError('Benchmark helpers must be copied outside the checkout before switching revisions')
        if os.environ.get('MAVEN_OPTS') != '-Xmx2g -XX:ActiveProcessorCount=4':
            raise ValueError('The benchmark requires exactly -Xmx2g -XX:ActiveProcessorCount=4 in MAVEN_OPTS')
        if any(os.environ.get(name) for name in ('MAVEN_ARGS', 'JAVA_TOOL_OPTIONS', 'JDK_JAVA_OPTIONS', '_JAVA_OPTIONS')):
            raise ValueError('Uncontrolled Maven/JVM argument environment is present')
        for variant, revision in revisions.items():
            if not re.fullmatch('[0-9a-f]{40}', revision):
                raise ValueError(f'{variant} revision must be a full lowercase commit SHA')
            if capture(['git', 'rev-parse', revision + '^{commit}'], root) != revision:
                raise ValueError(f'Cannot resolve the pinned {variant} commit')
        changed = set(capture(['git', 'diff', '--name-only', revisions['baseline'], revisions['candidate']], root).splitlines())
        if changed != CHANGED_FILES:
            raise ValueError(f'Unexpected candidate source changes: {sorted(changed)}')
        maven = str(Path(shutil.which('mvn') or '').resolve())
        java = str(Path(os.environ['JAVA_HOME']) / 'bin/java')
        command = [maven, '-o', '-B', '-ntp', f'-Dmaven.repo.local={repository}', 'clean', 'install', '-Pquick']
        versions = {'java': capture([java, '-version']), 'maven': capture([maven, '-v']),
                    'node': capture(['node', '--version']), 'npm': capture(['npm', '--version'])}
        if '25.0.5+8' not in versions['java'] or 'Apache Maven 3.9.16' not in versions['maven']:
            raise ValueError('Unexpected Java or Maven version')
        controls = {'host_id': '/'.join(os.environ.get(name, 'unknown') for name in
                                       ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_JOB', 'RUNNER_NAME')),
                    'java_version': versions['java'], 'maven_version': versions['maven'],
                    'heap': '2g', 'processors': 4, 'command': command, 'serial': True,
                    'offline': True, 'npm_offline': True, 'cache': str(repository)}
        controls_path = evidence / 'controls.json'
        write_json(controls_path, controls)
        sources = {}
        for variant, revision in revisions.items():
            records = {}
            for name in sorted(CHANGED_FILES):
                result = subprocess.run(['git', 'show', f'{revision}:{name}'], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                records[name] = hashlib.sha256(result.stdout).hexdigest() if result.returncode == 0 else None
            sources[variant] = {'tree': capture(['git', 'rev-parse', revision + '^{tree}'], root), 'files': records}
        write_json(evidence / 'manifest.json', {'labels': LABELS, 'revisions': revisions, 'controls': controls,
                   'versions': versions, 'sources': sources, 'workflow_commit': capture(['git', 'rev-parse', 'HEAD'], root),
                   'started_at': datetime.now(timezone.utc).isoformat(),
                   'measurement': 'Warm caches; same host/path; serial clean install; all test compilation retained; no reactor -T.',
                   'memory': 'Linux RUSAGE_CHILDREN maximum waited-child peak in KiB, not simultaneous process-tree RSS.'})

        def checkout(variant):
            if capture(['git', 'status', '--porcelain', '--untracked-files=no'], root):
                raise ValueError('Tracked files changed before snapshot switch')
            subprocess.run(['git', 'checkout', '--detach', revisions[variant]], cwd=root, check=True)

        def invoke(label, variant, argv, offline):
            folder = evidence / label
            folder.mkdir(exist_ok=True)
            call_controls = dict(controls, command=argv, offline=offline, npm_offline=offline)
            path = folder / 'controls.json'
            write_json(path, call_controls)
            environment = dict(os.environ, npm_config_offline='true' if offline else 'false')
            result = subprocess.run([sys.executable, str(HELPERS / 'run_maven_once.py'), '--root', str(root),
                                     '--output', str(folder), '--label', label, '--variant', variant,
                                     '--revision', revisions[variant], '--controls', str(path), '--', *argv], env=environment)
            return result.returncode

        def warm(label, variant, argv):
            code = invoke(label + '-offline', variant, argv, True)
            if code:
                log = (evidence / (label + '-offline') / 'build.log').read_text(errors='replace')
                if not DEPENDENCY_MISS.search(log):
                    raise ValueError(f'{label} failed for a reason other than an offline dependency miss')
                online = [arg for arg in argv if arg != '-o']
                if invoke(label + '-online', variant, online, False):
                    raise ValueError(f'{label} online dependency warmup failed')

        integration = [maven, '-o', '-B', '-ntp', f'-Dmaven.repo.local={repository}', '-Pquick',
                       '-pl', 'tools/runtime-osgi,testsuites/benchmark', '-DskipITs=false',
                       '-Dit.test=JellyBundleIT,BenchmarkJarIT', 'verify']
        metadata = [maven, '-o', '-B', '-ntp', f'-Dmaven.repo.local={repository}', '-Pquick',
                    '-pl', 'core/sail/lmdb', '-DskipTests=false', '-Dtest=BenchmarkMetadataSmokeTest', 'test']
        for variant in ('baseline', 'candidate'):
            phase = 'warm-' + variant
            checkout(variant)
            warm(phase, variant, command)
        # Warm test providers outside the timing sequence. Final clean/install
        # removes these reports, so the later validation must execute them again.
        phase = 'warm-focused-tests'
        warm('warm-integration', 'candidate', integration)
        warm('warm-metadata', 'candidate', metadata)

        for label in LABELS:
            phase = label
            variant = label.split('-')[0]
            checkout(variant)
            if invoke(label, variant, command, True):
                raise ValueError(f'{label} failed or its tracked sources changed')
            folder = evidence / label
            run_helper('inventory_test_outputs.py', '--root', root, '--output', folder / 'test-outputs.json')
            run_helper('artifact_inventory.py', label, '--root', root, '--repository', repository / 'org/eclipse/rdf4j',
                       '--install-log', folder / 'build.log', '--output', folder / 'artifacts.json')
        phase = 'timing-summary'
        run_helper('summarize.py', evidence)
        phase = 'output-comparisons'
        reference = evidence / 'baseline-a'
        for label in LABELS:
            if label == 'baseline-a':
                continue
            folder = evidence / label
            run_helper('compare_test_outputs.py', reference / 'test-outputs.json', folder / 'test-outputs.json',
                       '--output', folder / 'test-comparison.json')
            permitted = [item for pom in ALLOWED_POMS for item in ('--allow-pom', pom)]
            run_helper('compare_artifacts.py', reference / 'artifacts.json', folder / 'artifacts.json',
                       '--output', folder / 'artifact-comparison.json', *permitted)
        phase = 'focused-tests'
        if invoke('integration-validation', 'candidate', integration, True):
            raise ValueError('Integration tests failed with -Pquick -DskipITs=false')
        if invoke('metadata-validation', 'candidate', metadata, True):
            raise ValueError('LMDB benchmark metadata smoke test failed')
        check_reports(root, evidence)
        phase = 'distribution-smoke'
        run_helper('smoke_distribution.py', root, java, '--output-dir', evidence / 'distribution-smoke',
                   '--startup-timeout', 90, '--http-timeout', 15)
        write_json(evidence / 'result.json', {'success': True, 'phase': 'complete', 'measured_runs': LABELS,
                   'test_compilation': 'Exact compiled class, JMH metadata, and generated annotation source hashes match baseline across all six runs.',
                   'integration_override': '-Pquick -DskipITs=false; skipTests remains at the quick-profile default.',
                   'note': 'Two samples per variant are descriptive; allow-listed structural POM differences remain visible for review.'})
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        write_json(evidence / 'result.json', {'success': False, 'phase': phase, 'error': str(error)})
        print(f'Benchmark stopped during {phase}: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

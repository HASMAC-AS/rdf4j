#!/usr/bin/env python3
"""One fresh process per Maven invocation; Linux child resource usage is per run."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import time


def git(root, *args):
    return subprocess.check_output(['git', *args], cwd=root, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--label', required=True)
    parser.add_argument('--variant', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--controls', type=Path, required=True)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        parser.error('A Maven command is required')
    args.output.mkdir(parents=True, exist_ok=True)
    before = {'head': git(args.root, 'rev-parse', 'HEAD'),
              'tracked_status': git(args.root, 'status', '--porcelain', '--untracked-files=no')}
    if before['head'] != args.revision or before['tracked_status']:
        raise SystemExit('Refusing a build with an unexpected revision or tracked modifications')
    # Baseline subtracts the small provenance subprocess cost; ru_maxrss is the
    # maximum of all children, dominated by Maven, never summed across builds.
    usage_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started_at = datetime.now(timezone.utc).isoformat()
    start = time.monotonic()
    with (args.output / 'build.log').open('w', buffering=1) as log:
        process = subprocess.Popen(command, cwd=args.root, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, errors='replace')
        for line in process.stdout:
            stamp = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
            line = f'{stamp} {line}'
            log.write(line)
            sys.stdout.write(line)
        code = process.wait()
    elapsed = time.monotonic() - start
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    after = {'head': git(args.root, 'rev-parse', 'HEAD'),
             'tracked_status': git(args.root, 'status', '--porcelain', '--untracked-files=no')}
    record = {'label': args.label, 'variant': args.variant, 'revision': args.revision,
              'exit_code': code, 'source_stable': before == after,
              'source_before': before, 'source_after': after, 'started_at': started_at,
              'finished_at': datetime.now(timezone.utc).isoformat(),
              'elapsed_seconds': elapsed,
              'cpu_user_seconds': usage.ru_utime - usage_before.ru_utime,
              'cpu_system_seconds': usage.ru_stime - usage_before.ru_stime,
              'max_rss_kib': usage.ru_maxrss,
              'controls': json.loads(args.controls.read_text()), 'actual_command': command}
    (args.output / 'run.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
    print(json.dumps({key: record[key] for key in ('label', 'exit_code', 'elapsed_seconds', 'max_rss_kib', 'source_stable')}))
    return code if code else (0 if record['source_stable'] else 1)


if __name__ == '__main__':
    sys.exit(main())


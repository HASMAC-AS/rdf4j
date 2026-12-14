#!/usr/bin/env python3
"""Hash compiled tests, JMH metadata, and generated test annotation sources."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    paths = subprocess.check_output(['git', 'ls-files', 'pom.xml', '**/pom.xml'],
                                    cwd=args.root, text=True).splitlines()
    modules = {}
    for path in paths:
        module = Path(path).parent
        classes = args.root / module / 'target/test-classes'
        if not classes.is_dir():
            continue
        entries = {}
        for item in sorted(classes.rglob('*')):
            if item.is_file() and (item.suffix == '.class' or item.name in ('BenchmarkList', 'CompilerHints')):
                body = item.read_bytes()
                entries[item.relative_to(classes).as_posix()] = {'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()}
        generated = args.root / module / 'target/generated-test-sources/test-annotations'
        sources = {item.relative_to(generated).as_posix(): hashlib.sha256(item.read_bytes()).hexdigest()
                   for item in sorted(generated.rglob('*.java'))} if generated.exists() else {}
        modules[module.as_posix()] = {'entries': entries, 'generated_sources': sources,
                                    'classes': sum(name.endswith('.class') for name in entries)}
    result = {'modules': modules, 'total_classes': sum(item['classes'] for item in modules.values()),
              'total_generated_sources': sum(len(item['generated_sources']) for item in modules.values())}
    if not result['total_classes'] or not result['total_generated_sources']:
        raise SystemExit('No compiled test classes or generated test sources were found')
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(json.dumps({key: value for key, value in result.items() if key != 'modules'}))


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""Materialize the three pinned public-repository evaluation tasks."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
AGENT_ROOT = SOURCE.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--archive-dir', type=Path, help='Reuse previously downloaded {task}.tar.gz files')
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    paths = {
        'benchmark_workspace': str(workspace),
        'benchmark_source': str(SOURCE),
        'agent_root': str(AGENT_ROOT),
        'agent_config': str(args.config.resolve()),
    }
    if not args.config.is_file():
        parser.error('model config must exist')
    workspace.mkdir(parents=True)
    dependencies = workspace / 'dependencies'
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--target', str(dependencies),
                    '-r', str(SOURCE / 'requirements.txt')], check=True)
    template = json.loads((SOURCE / 'manifest.template.json').read_text(encoding='utf-8'))
    for task in template['tasks']:
        slug, tag, digest = task['source']
        name = task['id']
        archive = workspace / f'{name}.tar.gz'
        if args.archive_dir:
            shutil.copy2(args.archive_dir / archive.name, archive)
        else:
            url = f'https://codeload.github.com/{slug}/tar.gz/refs/tags/{tag}'
            with urllib.request.urlopen(url, timeout=60) as response, archive.open('wb') as output:
                shutil.copyfileobj(response, output)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise ValueError(f'Archive checksum mismatch for {name}')
        repo = workspace / 'repos' / name
        repo.mkdir(parents=True)
        subprocess.run(['tar', '-xzf', str(archive), '-C', str(repo),
                        '--strip-components=1', '--no-same-owner'], check=True)
        if name == 'humanize':
            version = repo / 'src' / 'humanize' / '_version.py'
            if not version.exists():
                version.write_text('__version__ = "4.11.0"\n', encoding='utf-8')
        shutil.copytree(dependencies, repo / 'benchdeps', ignore=shutil.ignore_patterns('__pycache__'))
        for key in ('repo_path', 'task_file', 'agent_cwd'):
            task[key] = task[key].format(**paths)
        for index in (0, len(task['agent_command']) - 1):
            task['agent_command'][index] = task['agent_command'][index].format(**paths)
        task['target_tests'][0][-1] = task['target_tests'][0][-1].format(**paths)
    manifest = workspace / 'manifest.json'
    manifest.write_text(json.dumps(template, indent=2) + '\n', encoding='utf-8')
    print(manifest)


if __name__ == '__main__':
    main()


#!/usr/bin/env python3
"""Independent, manifest-driven evaluator for repository coding tasks.

The evaluator copies each source repository to a fresh worktree, runs baseline
commands, invokes the agent, and runs target/regression commands outside the
agent process. Commands are argv arrays; do not put shell fragments in manifests.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import time

IGNORE = {'.git', '.venv', 'venv', '__pycache__', 'node_modules', 'build', 'dist', 'artifacts'}


def tree_digest(root):
    import hashlib
    result = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if name not in IGNORE]
        symlink_dirs = [name for name in dirs if (Path(folder)/name).is_symlink()]
        dirs[:] = [name for name in dirs if name not in symlink_dirs]
        for name in [*names, *symlink_dirs]:
            path = Path(folder) / name
            relative = str(path.relative_to(root))
            if path.is_symlink():
                result[relative] = 'symlink:' + os.readlink(path)
            else:
                mode = path.stat().st_mode
                if not stat.S_ISREG(mode):
                    raise ValueError(f'evaluation worktree contains a non-regular file: {relative}')
                fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
                result[relative] = f'{stat.S_IMODE(mode):04o}:{fingerprint}'
    return result


def run_process(command, cwd, timeout, log_path, env=None):
    start = time.monotonic()
    with Path(log_path).open('wb') as log:
        proc = subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, env=env,
                                start_new_session=(os.name == 'posix'))
        timed_out = False
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            if os.name == 'posix':
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            code = proc.wait()
    return {'command': command, 'exit_code': code, 'timeout': timed_out,
            'seconds': round(time.monotonic() - start, 3),
            'output_file': str(log_path), 'passed': code == 0 and not timed_out}


def expand(command, values):
    expanded=[]
    for part in command:
        value=str(part)
        for name,replacement in values.items():
            value=value.replace('{'+name+'}',str(replacement))
        expanded.append(value)
    return expanded


def retrieval_quality(expected, retrieved, ranking=None):
    """Return label-based precision/recall/F1 and reciprocal rank."""
    expected=set(expected)
    retrieved=set(retrieved)
    if not expected:
        return {'precision':None,'recall':None,'f1':None,'mrr':None}
    overlap=expected & retrieved
    precision=len(overlap)/len(retrieved) if retrieved else 0.0
    recall=len(overlap)/len(expected)
    f1=(2*precision*recall/(precision+recall)) if precision+recall else 0.0
    first=next((rank for rank,item in enumerate(ranking or (),1) if item in expected),None)
    return {'precision':precision,'recall':recall,'f1':f1,
            'mrr':(1/first if first else 0.0)}


def replay_changes(source, edited, replay, initial_tree, final_tree, changed_files):
    """Reconstruct the submitted file changes on untouched source."""
    shutil.copytree(source, replay, symlinks=True, ignore=shutil.ignore_patterns(*IGNORE))
    if tree_digest(replay) != initial_tree:
        raise ValueError('source differs from the evaluated baseline')
    for name in sorted(set(changed_files) - final_tree.keys(), reverse=True):
        (replay / name).unlink()
    for name in sorted(final_tree.keys() & set(changed_files)):
        original = edited / name
        destination = replay / name
        if original.is_symlink() or not original.is_file():
            raise ValueError(f'cannot replay a non-regular file: {name}')
        if not destination.resolve().is_relative_to(replay):
            raise ValueError(f'replay path escapes repository: {name}')
        if destination.is_dir():
            for folder, _, _ in os.walk(destination, topdown=False):
                Path(folder).rmdir()
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, destination)
    if tree_digest(replay) != final_tree:
        raise ValueError('replayed tree does not match the submitted tree')


def evaluate_task(task, output_dir):
    required = ('id', 'repo_path', 'task_file', 'agent_command', 'baseline_tests', 'target_tests', 'regression_tests')
    missing = [key for key in required if key not in task]
    if missing:
        raise ValueError(f"task missing fields: {', '.join(missing)}")
    source = Path(task['repo_path']).resolve()
    task_file = Path(task['task_file']).resolve()
    if not source.is_dir() or not task_file.is_file():
        raise ValueError('repo_path and task_file must exist')
    if not isinstance(task['agent_command'], list) or not task['agent_command']:
        raise ValueError('agent_command must be a non-empty argv array')
    if not isinstance(task['target_tests'], list) or not task['target_tests']:
        raise ValueError('target_tests must contain at least one command')
    if not isinstance(task['baseline_tests'], list) or not task['baseline_tests']:
        raise ValueError('baseline_tests must contain at least one command')
    if not isinstance(task['regression_tests'], list) or not task['regression_tests']:
        raise ValueError('regression_tests must contain at least one command')

    task_id = str(task['id'])
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', task_id) or task_id in ('.', '..'):
        raise ValueError('task id must be a safe path component')
    out_root = Path(output_dir).resolve()
    if out_root == source or out_root.is_relative_to(source):
        raise ValueError('evaluation output must be outside the source repository')
    task_out = out_root / task_id
    if task_out.exists():
        raise FileExistsError(f'evaluation output already exists: {task_out}')
    repo = task_out / 'repo'
    agent_out = task_out / 'agent-output'
    task_out.mkdir(parents=True)
    shutil.copytree(source, repo, symlinks=True,
                    ignore=shutil.ignore_patterns(*IGNORE))
    initial_tree = tree_digest(repo)
    agent_out.mkdir()
    timeout = int(task.get('timeout_seconds', 1800))
    values = {'repo_path': str(repo), 'task_file': str(task_file),
              'output_dir': str(agent_out), 'python': sys.executable}

    def run_suite(name, commands, worktree=repo):
        reports = []
        for index, command in enumerate(commands):
            if not isinstance(command, list) or not command:
                raise ValueError(f'{name} commands must be non-empty argv arrays')
            argv = expand(command, dict(values, repo_path=str(worktree)))
            log = task_out / f'{name}-{index + 1:02d}.txt'
            if task.get('strict'):
                sandbox = shutil.which('bwrap')
                if not sandbox:
                    raise RuntimeError('strict evaluation requires Bubblewrap')
                mounts = [part for path in ('/usr', '/bin', '/lib', '/lib64', '/etc')
                          if Path(path).exists() for part in ('--ro-bind', path, path)]
                mounts.extend(('--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp'))
                for fixture in task.get('fixtures', []):
                    fixture = str(Path(fixture).resolve(strict=True))
                    mounts.extend(('--ro-bind', fixture, fixture))
                command = [sandbox, '--die-with-parent', '--unshare-all', *mounts,
                           '--bind', str(worktree), str(worktree), '--chdir', str(worktree),
                           '--setenv', 'HOME', '/tmp', '--', *argv]
                env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
                       'PYTHONNOUSERSITE': '1'}
            else:
                command, env = argv, None
            report = run_process(command, worktree, int(task.get('test_timeout_seconds', 600)), log, env)
            report['command'] = argv
            reports.append(report)
        return reports

    baseline = run_suite('baseline', task.get('baseline_tests', []))
    red = run_suite('target-before', task['target_tests']) if task.get('strict') else []
    expected_red = not red or all(
        not item['timeout'] and item['exit_code'] == 1 for item in red)
    baseline_unchanged = tree_digest(repo) == initial_tree
    if (not baseline or any(not report['passed'] for report in baseline)
            or not baseline_unchanged or not expected_red):
        result = {'id': task['id'], 'status': 'invalid_baseline', 'baseline': baseline,
                  'baseline_unchanged': baseline_unchanged, 'target_before': red, 'agent': None,
                  'target_tests': [], 'regression_tests': [], 'output_dir': str(task_out)}
        (task_out / 'evaluation.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        return result

    protected_paths = {path for path in initial_tree
                       if any(Path(path).match(pattern) for pattern in task.get('protected_paths', []))}
    agent_cmd = expand(task['agent_command'], values)
    agent_env = None
    if task.get('strict'):
        agent_env = {name: value for name, value in os.environ.items()
                     if name in {'PATH', 'LANG', 'LC_ALL', 'REPOPILOT_CONFIG', 'REPOPILOT_BASE_URL',
                                 'REPOPILOT_MODEL', 'PYTHONDONTWRITEBYTECODE'}}
    agent = run_process(agent_cmd, task.get('agent_cwd', str(Path(__file__).resolve().parents[1])),
                        timeout, task_out / 'agent-process.txt', agent_env)
    target, regression, replay_error = [], [], None
    if not task.get('strict'):
        target = run_suite('target', task['target_tests'])
        regression = run_suite('regression', task['regression_tests'])
    final_tree = tree_digest(repo)
    changed_protected = sorted(path for path in protected_paths
                               if initial_tree[path] != final_tree.get(path))
    changed_files = sorted(path for path in (set(initial_tree) | set(final_tree))
                           if initial_tree.get(path) != final_tree.get(path))
    if task.get('strict') and not changed_protected:
        replay = task_out / 'replay'
        try:
            replay_changes(source, repo, replay, initial_tree, final_tree, changed_files)
        except (ValueError, OSError) as exc:
            replay_error = str(exc)
        else:
            target = run_suite('target', task['target_tests'], replay)
            if tree_digest(replay) != final_tree:
                replay_error = 'target tests modified the replayed source'
            regression = run_suite('regression', task['regression_tests'], replay)
            if tree_digest(replay) != final_tree:
                replay_error = 'evaluation commands modified the replayed source'
    functional = bool(target) and all(item['passed'] for item in target)
    compatible = bool(regression) and all(item['passed'] for item in regression)
    passed = (agent['passed'] and functional and compatible and not replay_error
              and not changed_protected and (bool(changed_files) or not task.get('require_changes', False)))
    summary_file = agent_out / 'summary.json'
    agent_summary = {}
    if summary_file.is_file():
        try:
            agent_summary = json.loads(summary_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
    model_usage = agent_summary.get('usage') or {}
    metrics = {'agent_seconds': agent['seconds'], 'model_usage': model_usage,
               'model_tokens_reported': model_usage.get('total_tokens'),
               'agent_status': agent_summary.get('status'),
               'agent_reason': agent_summary.get('reason')}
    retrieved=set(); retrieved_order=[]; retrieved_symbols=set(); retrieval_tokens=0; retrieval_calls=0
    events=agent_out/'events.jsonl'
    if events.is_file():
        for line in events.read_text(encoding='utf-8',errors='replace').splitlines():
            try: event=json.loads(line)
            except json.JSONDecodeError: continue
            if event.get('event')=='retrieval':
                retrieval_calls+=1
                query_metrics=event.get('metrics',{})
                retrieval_tokens+=int(query_metrics.get('retrieved_tokens_estimate',0))
                for path in event.get('top_files',[]):
                    if path not in retrieved:
                        retrieved.add(path); retrieved_order.append(path)
                retrieved_symbols.update(str(symbol).casefold() for symbol in event.get('top_symbols',[]))
    expected_files=set(task.get('expected_files',[]))
    expected_symbols={str(symbol).casefold() for symbol in task.get('expected_symbols',[])}
    eligible_expected=expected_files & set(initial_tree)
    eligible_retrieved=retrieved & set(initial_tree)
    file_quality=retrieval_quality(eligible_expected,eligible_retrieved,
                                   [path for path in retrieved_order if path in initial_tree])
    symbol_quality=retrieval_quality(expected_symbols,retrieved_symbols,sorted(retrieved_symbols))
    retrieval_metrics={'calls':retrieval_calls,'retrieved_tokens_estimate':retrieval_tokens,
                       'retrieved_files':sorted(retrieved),
                       'expected_files_absent_at_start':sorted(expected_files-set(initial_tree)),
                       'expected_file_precision':file_quality['precision'],
                       'expected_file_recall':file_quality['recall'],
                       'expected_file_f1':file_quality['f1'],
                       'expected_file_mrr':file_quality['mrr'],
                       'retrieved_symbols':sorted(retrieved_symbols),
                       'expected_symbol_precision':symbol_quality['precision'],
                       'expected_symbol_recall':symbol_quality['recall'],
                       'expected_symbol_f1':symbol_quality['f1']}
    result = {'id': task['id'], 'status': 'passed' if passed else 'failed',
              'baseline': baseline, 'target_before': red, 'agent': agent, 'target_tests': target,
              'functional': functional, 'compatible': compatible, 'replay_error': replay_error,
              'regression_tests': regression, 'retrieval_metrics':retrieval_metrics,
              'metrics':metrics,'changed_files':changed_files,'changed_protected':changed_protected,
              'output_dir': str(task_out)}
    (task_out / 'evaluation.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    manifest = json.loads(Path(args.manifest).read_text(encoding='utf-8-sig'))
    tasks = manifest.get('tasks')
    if not isinstance(tasks, list) or not tasks:
        parser.error('manifest must contain a non-empty tasks list')
    ids = [str(task.get('id', '')) for task in tasks]
    if len(ids) != len(set(ids)) or any(not item for item in ids):
        parser.error('task ids must be non-empty and unique')
    out = Path(args.output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    results = [evaluate_task(task, out) for task in tasks]
    report = {'passed': sum(x['status'] == 'passed' for x in results),
              'failed': sum(x['status'] == 'failed' for x in results),
              'invalid_baseline': sum(x['status'] == 'invalid_baseline' for x in results),
              'tasks': results}
    evaluated = report['passed'] + report['failed']
    report['success_rate'] = report['passed'] / evaluated if evaluated else None
    report['agent_seconds'] = round(sum(x.get('metrics', {}).get('agent_seconds', 0) for x in results), 3)
    report['model_tokens_reported'] = sum(x.get('metrics', {}).get('model_tokens_reported') or 0 for x in results)
    (out / 'summary.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('passed', 'failed', 'invalid_baseline')}))
    return 0 if report['failed'] == 0 and report['invalid_baseline'] == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())

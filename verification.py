"""Run observable requirement checks against both repository versions."""

import ast
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time

MAX_CHECKS = 8
MAX_SOURCE = 6000
PASS = 'REPOPILOT_PROBE_PASS'
FAIL = 'REPOPILOT_PROBE_ASSERTION'
MISSING = 'REPOPILOT_PROBE_MISSING_API'
PATTERNS = {
    'text': ('empty or whitespace', 'non-ASCII', 'escaping or delimiter boundaries'),
    'sequence': ('empty or singleton', 'one-shot iterator', 'ordering and duplicates'),
    'numeric': ('zero', 'invalid negative values', 'upper or lower bounds'),
    'api': ('default calls', 'invalid arguments', 'return type', 'public imports'),
    'io': ('missing or empty input', 'encoding', 'deterministic output', 'resource lifetime'),
}


def edge_hints(task):
    """Suggest inputs to assess, without inferring undocumented behaviors."""
    import re
    keywords = {
        'text': r'text|string|escape|parse|separator|encoding|character|字符串|转义',
        'sequence': r'iterat|list|array|collection|sequence|元组|列表',
        'numeric': r'number|size|count|limit|float|cap|数字|大小|数量',
        'api': r'api|argument|option|parameter|keyword|compatib|public|接口|兼容',
        'io': r'file|stream|path|cli|input|文件|命令行',
    }
    return {name: PATTERNS[name] for name, pattern in keywords.items() if re.search(pattern, task, re.I)}


def normalize_probe(source):
    if not isinstance(source, str) or len(source) > MAX_SOURCE:
        raise ValueError('probe source must be a Python string of at most 6000 characters')
    tree = ast.parse(source, filename='probe.py')
    checks = [node for node in tree.body if isinstance(node, ast.FunctionDef)
              and node.name == 'check']
    if not checks and tree.body:
        body = ast.unparse(tree)
        source = 'def check():\n' + '\n'.join('    '+line if line else '' for line in body.splitlines()) + '\n'
        tree = ast.parse(source, filename='probe.py')
        checks = [tree.body[0]]
    if len(checks) != 1 or checks[0].decorator_list or any(
        isinstance(node, ast.Name) and node.id.startswith('_repopilot_')
        for node in ast.walk(tree)
    ):
        raise ValueError('define one undecorated check() function')
    args = checks[0].args
    if args.posonlyargs or args.args or args.kwonlyargs or args.vararg or args.kwarg:
        raise ValueError('check() must take no arguments')
    assertions = [node for node in ast.walk(checks[0]) if isinstance(node, ast.Assert)]
    explicit_assertions = any(isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)
                              and isinstance(node.exc.func, ast.Name) and node.exc.func.id=='AssertionError'
                              for node in ast.walk(checks[0]))
    if not explicit_assertions and not any(
        any(isinstance(part, (ast.Name, ast.Call, ast.Attribute, ast.Subscript))
            for part in ast.walk(node.test)) for node in assertions
    ):
        raise ValueError('check() must assert an observable result')
    # The harness calls check exactly once, including when a submitted script already calls it.
    invocations = [node for node in tree.body if isinstance(node, ast.Expr)
                   and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                   and node.value.func.id == 'check' and not node.value.args and not node.value.keywords]
    if invocations:
        lines = source.splitlines(keepends=True)
        for node in invocations:
            if lines[node.lineno-1].strip() == 'check()':
                lines[node.lineno-1] = '\n'
        source = ''.join(lines)
    return source


HARNESS = """
import sys as _repopilot_sys
import traceback as _repopilot_traceback

def _repopilot_checkout_module(name):
    module = _repopilot_sys.modules.get(name)
    location = getattr(module, '__file__', None)
    return isinstance(location, str) and location.startswith('/workspace/repo/')

try:
    check()
except AssertionError as _repopilot_error:
    _repopilot_frames = _repopilot_traceback.extract_tb(_repopilot_error.__traceback__)
    _repopilot_traceback.print_exc()
    if _repopilot_frames[-1].filename == __file__:
        print('REPOPILOT_PROBE_ASSERTION')
        _repopilot_sys.exit(17)
    _repopilot_sys.exit(18)
except (AttributeError, ImportError) as _repopilot_error:
    _repopilot_frames = _repopilot_traceback.extract_tb(_repopilot_error.__traceback__)
    _repopilot_traceback.print_exc()
    _repopilot_direct = _repopilot_frames[-1].filename == __file__
    _repopilot_feature = False
    if _repopilot_direct and type(_repopilot_error) is AttributeError:
        _repopilot_obj = _repopilot_error.obj
        _repopilot_feature = (
            _repopilot_checkout_module(getattr(_repopilot_obj, '__name__', ''))
            or _repopilot_checkout_module(getattr(type(_repopilot_obj), '__module__', ''))
        )
    elif _repopilot_direct and type(_repopilot_error) is ImportError:
        _repopilot_feature = (str(_repopilot_error).startswith('cannot import name ')
                              and _repopilot_checkout_module(_repopilot_error.name))
    if _repopilot_feature:
        print('REPOPILOT_PROBE_MISSING_API')
        _repopilot_sys.exit(19)
    _repopilot_sys.exit(18)
else:
    print('REPOPILOT_PROBE_PASS')
"""


def materialize_initial(snapshot, blobs, destination):
    manifest = json.loads(snapshot.read_text(encoding='utf-8'))
    destination.mkdir()
    for name, entry in manifest.items():
        path = destination / name
        if not path.resolve().is_relative_to(destination):
            raise ValueError('invalid path in original snapshot')
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(blobs / entry['sha256'], path)
        path.chmod(entry['mode'])


def run_probe(repo, dependencies, script, transcript, deadline):
    bwrap = shutil.which('bwrap')
    if not bwrap:
        raise RuntimeError('Bubblewrap is required for behavioral probes')
    timeout = min(35, deadline - time.monotonic())
    if timeout <= 0:
        return {'status': 'deadline', 'output': str(transcript.name)}
    mounts = [item for path in ('/usr', '/bin', '/lib', '/lib64', '/etc')
              if Path(path).exists() for item in ('--ro-bind', path, path)]
    mounts += ['--ro-bind', str(repo), '/workspace/repo',
               '--ro-bind', str(script), '/workspace/probe.py']
    if dependencies.is_dir():
        mounts += ['--ro-bind', str(dependencies), '/workspace/probe-dependencies']
    command = [bwrap, '--die-with-parent', '--unshare-all', '--clearenv', *mounts,
               '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--chdir', '/workspace/repo',
               '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'LC_ALL', 'C.UTF-8',
               '--setenv', 'HOME', '/tmp', '--setenv', 'PYTHONPATH',
               '/workspace/repo/src:/workspace/repo:/workspace/probe-dependencies',
               '--', '/usr/bin/python3', '-B', '-s', '/workspace/probe.py']
    with transcript.open('wb') as output:
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            return {'status': 'timeout', 'output': transcript.name}
    with transcript.open('rb') as output:
        output.seek(max(0, transcript.stat().st_size - 1800))
        tail = output.read().decode('utf-8', errors='replace').strip()
    marker = tail.splitlines()[-1] if tail else ''
    statuses = {(0,PASS): 'passed', (17,FAIL): 'assertion_failed', (19,MISSING): 'missing_api'}
    status = statuses.get((code,marker), 'execution_error')
    return {'status': status, 'exit_code': code, 'output': transcript.name, 'diagnostic': tail}


def missing_compile_symbols(report, expected):
    """Identify missing task symbols while keeping unrelated build errors separate."""
    text = report.get('diagnostic','')
    if report['status'] not in {'execution_error','assertion_failed'} or not expected:
        return []
    messages = [line for line in text.splitlines() if
                ' error:' in line or 'undefined reference to' in line
                or ('undefined symbol:' in line and '.so:' in line)]
    symbols = []
    for message in messages:
        if 'collect2: error: ld returned' in message:
            continue
        match = re.search(
            r"(?:implicit declaration of function|use of undeclared identifier|undefined reference to) "
            r"[`'‘“]([A-Za-z_][A-Za-z0-9_]*)['’”]", message)
        if not match:
            match = re.search(r'(?:/tmp/|/workspace/repo/)\S+\.so: undefined symbol: ([A-Za-z_][A-Za-z0-9_]*)',
                              message)
        if not match or match[1] not in expected:
            return []
        symbols.append(match[1])
    return sorted(set(symbols))


class BehavioralVerification:
    def __init__(self, repo, out, deadline, snapshot, digest, required):
        self.repo, self.out, self.deadline = repo, out, deadline
        self.snapshot, self.digest, self.required = snapshot, digest, required
        self.records = []
        self.task_attempt_limit = 16

    def current(self, fingerprint):
        return {row['name']: row for row in self.records
                if row['fingerprint'] == fingerprint and row['accepted']}

    def remaining(self):
        return max(0,self.task_attempt_limit-len(self.records))

    def verify(self, checks, criteria, fingerprint, current_snapshot, expected_symbols=()):
        if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS:
            raise ValueError(f'provide between one and {MAX_CHECKS} checks')
        prepared = []
        seen = set()
        cached = {(row['criterion_id'], row['kind'], row['probe_sha256']):row
                  for row in self.records if row['fingerprint']==fingerprint}
        repeated = []
        for entry in checks:
            kind, criterion, source = (entry[key] for key in ('kind', 'criterion_id', 'source'))
            if criterion not in criteria or kind not in ('changed', 'preserved'):
                raise ValueError('each check needs a known criterion_id and changed or preserved kind')
            source = normalize_probe(source)
            checksum = hashlib.sha256(source.encode()).hexdigest()
            key = (criterion, kind, checksum)
            if key in seen:
                continue
            seen.add(key)
            if key in cached:
                repeated.append(dict(cached[key], reused=True))
            else:
                prepared.append((kind, criterion, source, checksum))
        prepared = prepared[:self.remaining()]
        if not prepared:
            return repeated

        output_dir = self.out / 'behavioral-verification'
        output_dir.mkdir(exist_ok=True)
        results = []
        with tempfile.TemporaryDirectory(prefix='original-', dir=output_dir) as temporary:
            original = Path(temporary) / 'repo'
            candidate = Path(temporary) / 'candidate'
            blobs = self.snapshot.parent.parent / 'blobs'
            materialize_initial(self.snapshot, blobs, original)
            materialize_initial(current_snapshot, blobs, candidate)
            dep = self.repo / 'benchdeps'
            for kind, criterion, source, checksum in prepared:
                name = f'behavioral-probe-{len(self.records)+1:03d}'
                script = output_dir / f'{name}.py'
                script.write_text(source + '\n\n' + HARNESS, encoding='utf-8')
                before = run_probe(original, dep, script, output_dir / f'{name}-before.txt', self.deadline)
                after = run_probe(candidate, dep, script, output_dir / f'{name}-after.txt', self.deadline)
                if kind=='changed' and after['status']=='passed':
                    symbols = missing_compile_symbols(before, expected_symbols)
                    if symbols:
                        before.update(status='missing_api', missing_symbols=symbols)
                expected = {'assertion_failed','missing_api'} if kind == 'changed' else {'passed'}
                result = {'name': name, 'criterion_id': criterion, 'kind': kind, 'probe_sha256': checksum,
                          'fingerprint': fingerprint, 'before': before, 'after': after,
                          'accepted': before['status'] in expected and after['status'] == 'passed'
                                      and self.digest() == fingerprint}
                self.records.append(result)
                results.append(result)
                (output_dir / 'evidence.json').write_text(json.dumps(self.records, indent=2), encoding='utf-8')
        return [*results, *repeated]

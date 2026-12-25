"""Small policies shared by development, verification and transport."""

import ast
import io
import json
import re
import tokenize
from pathlib import Path


PLAN_GUIDANCE = (
    'Plan a maximum of four substantive criteria. Group cases of the same observable behavior '
    'under one criterion, including all task-specified edge cases in its description. '
    'Use the task text and current repository contract. The controller handles running the '
    'original suite and tracking test files. Do not add criteria for these procedural steps, '
    'an unstated file, a guessed signature, or an unrequested implementation convention. '
    'Create or modify production code first. Add repository tests when the user requests them. '
    'The behavioral reviewer runs additional checks separately from the submitted files.'
)

FOCUSED_REVIEW = (
    'Review pending behavior on the public API. Make one verify_probes call with a check for '
    'each remaining substantive criterion (at most four). Cover the examples, edge cases, '
    'and error semantics together in that criterion’s script. Compute expected values directly '
    'from the task or use existing public helpers if the task explicitly says to reuse them. '
    'Do not guess internal names, implementation files, optional annotations, display strings, '
    'or additional behavior. For new Python APIs, check availability with hasattr before '
    'calling. For new C APIs compile the harness together with the implementation under /tmp '
    'and use a raw Python string for C fixture code. Do not invoke pytest or unittest inside '
    'a probe. Read the already recorded test identities and use mark_requirement where they '
    'directly cover the behavior. A failing check warrants checking its own expectations '
    'and setup against the exact task before suggesting a code change. '
    'An accepted proof covers its assigned criterion automatically.'
)


def procedure_criterion(text):
    """Recognize only test-run administration and leave behavioral checks alone."""
    text = re.sub(r'^(?:[A-Z]\d+(?:\.\d+)?):\s*', '', text.strip(), flags=re.I)
    return bool(re.fullmatch(
        r'(?:the )?(?:original |frozen |same |baseline |scoped |regression |verification |'
        r'post[- ]edit |pre[- ]edit |test |full )*'
        r'(?:command|suite|regression|baseline|tests?)'
        r'(?: (?:is |was |are )?(?:run|executed|passes|pass|runs)'
        r'| with phase=(?:baseline|verification) (?:is run|passes|runs))'
        r'(?: once)?(?: before edits| after edits| with no new failures| \(frozen\))?'
        r'(?: \(frozen\))?\.?',text,flags=re.I))


def suite_failed_files(report, original):
    """Identify generated Python tests directly implicated by their runner."""
    output = report.get('output','')
    failures = [name for name,value in report.get('test_outcomes',{}).items() if value=='failed']
    refs = re.findall(r'File ["\'](?:/workspace/repo/)?([^"\']+\.py)["\']',output)
    paths = set()
    for path in report.get('files_after',{}).keys() - original.keys():
        if not re.search(r'(^|/)test_[^/]+\.py$',path):
            continue
        stem = Path(path).stem
        if path in refs or any(
            name.startswith(path+'::') or re.search(r'\('+re.escape(stem)+r'\.',name)
            for name in failures
        ):
            paths.add(path)
    return sorted(paths)


def raw_native_fixture(source):
    """Preserve a C string escape lost when Python decodes a new test fixture."""
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1]+len(line))
    edits = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.STRING:
            continue
        try:
            value = ast.literal_eval(token.string)
        except (SyntaxError,ValueError):
            continue
        if not isinstance(value,str) or not re.search(r'(?m)^\s*#\s*include\b',value):
            continue
        inner = []
        for match in re.finditer(r'\(\s*"(?=[{\[])',value):
            start = match.end()
            try:
                _, end = json.JSONDecoder().raw_decode(value,start)
            except ValueError:
                continue
            if not re.match(r'"\s*[),]',value[end:]) or '"' not in value[start:end]:
                continue
            inner.append((start-1,end+1,json.dumps(value[start:end],ensure_ascii=True)))
        if inner:
            for start,end,replacement in reversed(inner):
                value = value[:start]+replacement+value[end:]
            replacement = repr(value)
        elif (token.string.startswith(('"""',"'''")) and r'\"' in token.string
              and not re.search(r'\\(?!")',token.string)):
            replacement = 'r'+token.string
        else:
            continue
        start,end = token.start,token.end
        edits.append((offsets[start[0]-1]+start[1],offsets[end[0]-1]+end[1],replacement))
    result = source
    for start,end,replacement in reversed(edits):
        result = result[:start]+replacement+result[end:]
    ast.parse(result)
    return result


def compile_fixture_failure(report):
    return bool(re.search(
        r'/tmp/[^\n:]+\.(?:c|cc|cpp):\d+(?::\d+)?:\s+(?:fatal )?error:.*'
        r'(?:expected|missing terminating|stray)',report.get('output',''),flags=re.I))

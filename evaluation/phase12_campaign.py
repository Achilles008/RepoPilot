"""Run a two-version, paired repository benchmark on one InfiniLM endpoint."""

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import statistics
import time
import urllib.request

from runner import evaluate_task


def write_json(path, document):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(document, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def campaign_row(result):
    agent = result.get('agent') or {}
    metrics = result.get('metrics') or {}
    return {'task': result['id'], 'status': result['status'],
            'functional': result.get('functional'), 'compatibility': result.get('compatible'),
            'exit_code': agent.get('exit_code'), 'seconds': agent.get('seconds'),
            'tokens': metrics.get('model_tokens_reported'), 'reason': metrics.get('agent_reason')}


def aggregate(rows):
    completed = [row for row in rows if row['status'] in ('passed', 'failed')]
    times = [row['seconds'] for row in completed if row['seconds'] is not None]
    tokens = [row['tokens'] for row in completed if row['tokens'] is not None]
    passing = sum(row['status']=='passed' for row in completed)
    return {'completed':len(completed), 'passed':passing,
            'functional':sum(row['functional'] is True for row in completed),
            'compatible':sum(row['compatibility'] is True for row in completed),
            'invalid_or_interrupted':len(rows)-len(completed),
            'success_rate':passing/len(completed) if completed else None,
            'median_seconds':statistics.median(times) if times else None,
            'median_tokens':statistics.median(tokens) if tokens else None,
            'total_tokens':sum(tokens) if tokens else None,
            'reported_token_cases':len(tokens),
            'tokens_per_success':sum(tokens)/passing if len(tokens)==len(completed) and passing else None}


def run_lane(tasks, root, baseline, candidate, lane, lanes):
    rows = {'02e':[], 'v3':[]}
    for index, task in enumerate(tasks):
        if index % lanes != lane:
            continue
        variants = [('02e',baseline),('v3',candidate)]
        if (index // lanes + lane) % 2:
            variants.reverse()
        for label, source in variants:
            output = root / label
            previous = output / task['id'] / 'evaluation.json'
            if previous.is_file():
                result = json.loads(previous.read_text(encoding='utf-8'))
            else:
                if previous.parent.exists():
                    previous.parent.rename(previous.parent.with_name(
                        f'{previous.parent.name}.interrupted-{time.time_ns()}'))
                current = dict(task, agent_cwd=str(source),
                               agent_command=['./run_agent.sh', '--repo-path', '{repo_path}',
                                              '--task-file', '{task_file}', '--output-dir', '{output_dir}'])
                try:
                    result = evaluate_task(current, output)
                except (ValueError, OSError, RuntimeError) as exc:
                    result = {'id':task['id'], 'status':'evaluation_error',
                              'metrics':{'agent_reason':f'{type(exc).__name__}: {exc}'}}
                    previous.parent.mkdir(parents=True, exist_ok=True)
                    write_json(previous, result)
            row = campaign_row(result)
            rows[label].append(row)
            print(label, row, flush=True)
            write_json(root/'progress.json', {version:{'summary':aggregate(values), 'tasks':values}
                                             for version, values in rows.items()})


def combine(output):
    versions = {'02e':{},'v3':{}}
    for path in sorted(output.glob('lane-*/progress.json')):
        progress = json.loads(path.read_text(encoding='utf-8'))
        for version, data in progress.items():
            for row in data['tasks']:
                if row['task'] in versions[version]:
                    raise ValueError(f'duplicate campaign task: {row["task"]} ({version})')
                versions[version][row['task']] = row
    present = versions['02e'].keys() & versions['v3'].keys()
    paired = {name for name in present if all(versions[version][name]['status'] in ('passed','failed')
                                               for version in versions)}
    common_successes = {name for name in paired if all(versions[version][name]['status']=='passed'
                                                        for version in versions)}
    report = {'paired_tasks':len(paired), 'present_in_both':len(present),
              'both_passed':len(common_successes), 'versions':{}}
    for version, rows in versions.items():
        report['versions'][version] = {'all_completed':aggregate(list(rows.values())),
                                      'paired':aggregate([rows[task] for task in paired]),
                                      'both_passed':aggregate([rows[task] for task in common_successes])}
    write_json(output/'comparison.json', report)
    temporary = output/'comparison.csv.tmp'
    with temporary.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=(
            'version','task','status','functional','compatibility','exit_code','seconds','tokens','reason'))
        writer.writeheader()
        for version, tasks in versions.items():
            writer.writerows(dict(row, version=version) for _,row in sorted(tasks.items()))
    temporary.replace(output/'comparison.csv')
    print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--combine', action='store_true')
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--endpoint')
    parser.add_argument('--lane', type=int, default=0)
    parser.add_argument('--lanes', type=int, default=2)
    args = parser.parse_args()
    if args.combine:
        combine(args.output_dir)
        return
    if any(item is None for item in (args.manifest,args.baseline,args.candidate,args.endpoint,args.config)):
        parser.error('a campaign lane needs manifest, baseline, candidate, config and endpoint')
    if not 0 <= args.lane < args.lanes:
        parser.error('expected 0 <= lane < lanes')
    manifest = args.manifest.read_bytes()
    tasks = json.loads(manifest)['tasks']
    names = [task['id'] for task in tasks]
    if len(set(names)) != len(names) or any(not task.get('strict') for task in tasks):
        parser.error('each task must be unique and use strict independent evaluation')
    with urllib.request.urlopen(args.endpoint.rstrip('/')+'/models',timeout=8) as response:
        model_list = json.load(response)
    if not any(model.get('owned_by')=='infinilm' and model.get('id')=='Qwen3.8-27B'
               for model in model_list['data']):
        raise RuntimeError('expected the Qwen3.8-27B InfiniLM endpoint')
    os.environ.update(REPOPILOT_CONFIG=str(args.config.resolve()), REPOPILOT_BASE_URL=args.endpoint,
                      REPOPILOT_MODEL='Qwen3.8-27B', PYTHONDONTWRITEBYTECODE='1')
    out = args.output_dir.resolve()/f'lane-{args.lane}'
    out.mkdir(parents=True, exist_ok=True)
    metadata = {'manifest_sha256':hashlib.sha256(manifest).hexdigest(), 'endpoint':args.endpoint,
                'config_sha256':hashlib.sha256(args.config.read_bytes()).hexdigest(),
                'revisions':{label:hashlib.sha256((source/'agent.py').read_bytes()).hexdigest()
                             for label,source in [('02e',args.baseline),('v3',args.candidate)]}}
    previous = out/'run.json'
    if previous.exists() and json.loads(previous.read_text(encoding='utf-8')) != metadata:
        raise RuntimeError('campaign inputs changed; use a new output directory')
    write_json(previous, metadata)
    run_lane(tasks, out, args.baseline.resolve(), args.candidate.resolve(), args.lane, args.lanes)


if __name__ == '__main__':
    main()

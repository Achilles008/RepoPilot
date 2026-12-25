#!/usr/bin/env python3
"""Compare independently evaluated runs using API-reported token counts."""
import argparse
import json
from pathlib import Path


def collect(folder):
    rows = {}
    for path in sorted(folder.glob('*/evaluation.json')):
        report = json.loads(path.read_text(encoding='utf-8'))
        agent = report.get('agent') or {}
        summary_path = path.parent / 'agent-output' / 'summary.json'
        summary = json.loads(summary_path.read_text(encoding='utf-8')) if summary_path.is_file() else {}
        metrics = report.get('metrics') or {}
        usage = metrics.get('model_usage') or summary.get('usage') or {}
        rows[report['id']] = {
            'evaluation': report['status'],
            'agent_status': metrics.get('agent_status') or summary.get('status'),
            'agent_seconds': agent.get('seconds'),
            'prompt_tokens': usage.get('prompt_tokens'),
            'completion_tokens': usage.get('completion_tokens'),
            'total_tokens': usage.get('total_tokens'),
            'target_passed': bool(report['target_tests']) and all(x['passed'] for x in report['target_tests']),
            'regression_passed': bool(report['regression_tests']) and all(x['passed'] for x in report['regression_tests']),
            'reason': metrics.get('agent_reason') or summary.get('reason'),
        }
    return rows


def compare(baseline, candidate):
    paired = set(baseline) & set(candidate)
    report = {
        'paired_tasks': sorted(paired),
        'baseline_only': sorted(set(baseline) - paired),
        'candidate_only': sorted(set(candidate) - paired),
    }
    for label, rows in [('baseline', baseline), ('candidate', candidate)]:
        tasks = {key: rows[key] for key in sorted(paired)}
        evaluated = [row for row in tasks.values() if row['evaluation'] in ('passed', 'failed')]
        passed = sum(row['evaluation'] == 'passed' for row in evaluated)
        tokens = [row['total_tokens'] for row in evaluated if row['total_tokens'] is not None]
        report[label] = {
            'passed': passed,
            'evaluated': len(evaluated),
            'invalid_baselines': sum(row['evaluation'] == 'invalid_baseline' for row in tasks.values()),
            'success_rate': passed / len(evaluated) if evaluated else None,
            'agent_seconds': round(sum(row['agent_seconds'] or 0 for row in evaluated), 3),
            'api_reported_tokens': sum(tokens) if tokens else None,
            'tasks_reporting_tokens': len(tokens),
            'tasks': tasks,
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--candidate', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(collect(args.baseline), collect(args.candidate)), indent=2))


if __name__ == '__main__':
    main()

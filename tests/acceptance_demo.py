"""Independent acceptance: kept outside the repository given to the agent."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

repo = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location('demo_report', repo/'report.py')
report = importlib.util.module_from_spec(spec); spec.loader.exec_module(report)
for values in ([], [1,2,3], [-5,0,5], [2], [2,2,2]):
    baseline = {'count':len(values), 'total':sum(values)}
    assert report.summarize(iter(values)) == baseline
    expected = dict(baseline, mean=sum(values)/len(values) if values else None,
                    min=min(values) if values else None, max=max(values) if values else None)
    assert report.summarize(iter(values), include_stats=True) == expected
for args, enabled in ((['1','2','3'], False), (['--stats','-2','4'], True), (['--stats'], True)):
    output = subprocess.check_output([sys.executable, str(repo/'cli.py'), *args], cwd=repo, text=True)
    values = [int(x) for x in args if x != '--stats']
    assert json.loads(output) == report.summarize(values, include_stats=enabled)
print('Independent acceptance passed: iterables, empty, negatives, defaults and CLI')

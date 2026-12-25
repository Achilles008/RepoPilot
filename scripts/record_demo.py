"""Run independent acceptance after the agent exits and preserve evidence separately."""
import json
from pathlib import Path
import subprocess
import sys
import time

root = Path(__file__).resolve().parents[1]
repo, output = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
steps = [
    [sys.executable, str(root/'tests/acceptance_demo.py'), str(repo)],
    [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'],
]
reports = []
for args in steps:
    p = subprocess.run(args, cwd=repo, text=True, capture_output=True, timeout=60)
    reports.append({'command':args,'exit_code':p.returncode,'stdout':p.stdout,'stderr':p.stderr})
(output/'independent_acceptance.json').write_text(json.dumps({'time':time.time(),'evaluator':'external to target repo',
    'passed':all(r['exit_code']==0 for r in reports),'reports':reports},indent=2))
print(json.dumps({'passed':all(r['exit_code']==0 for r in reports)}))
sys.exit(0 if all(r['exit_code']==0 for r in reports) else 1)

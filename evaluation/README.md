# Independent evaluator

The evaluator runs each task in a fresh copy of its source repository. It runs the declared baseline before the Agent, invokes the Agent on the copied repository, then executes target and regression commands itself. Test commands use argv arrays and run outside the Agent process; they are not writable through the Agent's repository sandbox.

Use `manifest.example.json` as the schema reference. Each task declares:

- `repo_path` and `task_file` as source inputs;
- `agent_command` as an argv list; `{repo_path}`, `{task_file}`, `{output_dir}`, and `{python}` are substituted;
- at least one `baseline_tests`, `target_tests`, and `regression_tests` command;
- optional per task time limits and `agent_cwd`.

Run it with:

```bash
python3 evaluation/runner.py --manifest evaluation/manifest.json --output-dir /tmp/agent-eval
```

The output contains the isolated working copy, Agent output, command logs, per task `evaluation.json`, and aggregate `summary.json`. A task passes only when its clean baseline passes, the Agent exits successfully, and all external target and regression commands pass. A baseline command that modifies repository files invalidates the task setup.

The bundled real-repository manifest records scoped pytest regressions and separate
target acceptance for each repository. Evaluation requires a clean baseline.
The scoped results cannot establish coverage of an entire upstream test suite.
See the release evaluation report in `[双轮独立评测](../docs/v314r-release/README.md)`.

Reproduce the bundled demo from this project root with an active model endpoint:

```bash
cp -a examples/starter /tmp/repopilot-demo-repo
./run_agent.sh --repo-path /tmp/repopilot-demo-repo --task-file examples/verified-task.md --output-dir /tmp/repopilot-demo-output
python3 scripts/record_demo.py /tmp/repopilot-demo-repo /tmp/repopilot-demo-output
```

Use fresh directories for each run. For a real-repository example from the midterm campaign, see [Cachetools](../docs/demo-cachetools/README.md).

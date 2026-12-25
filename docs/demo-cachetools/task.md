Add a read-only Cache.remaining_size property representing maxsize minus currsize.
It must track insertions, replacements, deletions, evictions and custom getsizeof.
It must work on subclasses such as LRUCache and preserve existing eviction behavior.

Baseline test command:
```bash
env PYTHONPATH=src:.:benchdeps PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 COVERAGE_FILE=/tmp/repopilot-eval-coverage HYPOTHESIS_STORAGE_DIRECTORY=/tmp/repopilot-hypothesis python3 -m pytest -v -o addopts= --color=no -p no:cacheprovider tests
```

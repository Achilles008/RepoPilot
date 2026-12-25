Add a public packaging.utils.canonicalize_names(names, *, validate=False) helper. Accept an iterable of project name strings including one-shot generators. Normalize each using canonicalize_name with the validate flag, drop duplicates after normalization, preserve first-seen order, and return a tuple. Treat a bare str as invalid input and raise TypeError. Keep canonicalize_name behavior unchanged. Add tests and update docs.

Run this exact scoped regression command before and after edits:

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:benchdeps python3 -m pytest -v -o addopts= -p no:cacheprovider tests -k 'test_utils or test_rc1'

Put new tests in tests/test_rc1_feature.py so this command includes them. Preserve existing tests. Ignore benchdeps (provided test dependencies).

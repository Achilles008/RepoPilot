Add public humanize.naturalrange(start, stop, *, separator='–') in the numeric helpers, exported from humanize. Format endpoints using intcomma so existing locale and decimal formatting apply. For numerically equal endpoints return only the first formatted endpoint. Preserve supplied order for descending bounds. Insert the separator verbatim with no extra whitespace. Inputs are finite ints, floats, or Decimals. Add tests and keep existing output unchanged.

Run this exact scoped regression command before and after edits:

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:benchdeps python3 -m pytest -v -o addopts= -p no:cacheprovider tests -k 'test_lists or test_number or test_rc1'

Put new tests in tests/test_rc1_feature.py so this command includes them. Preserve existing tests. Ignore benchdeps (provided test dependencies).

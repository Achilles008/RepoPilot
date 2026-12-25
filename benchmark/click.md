Add a public DelimitedList(click.ParamType) for one CLI argument containing delimited items. Constructor DelimitedList(item_type=click.STRING, separator=',') accepts a Click parameter type or Python type accepted by Click. Split strings on the separator, strip each item, convert with the declared type, and return a tuple. An empty input string returns (). Reject empty fields in a nonempty input and reject an empty separator at construction. Pass None through and accept list or tuple defaults by converting each element. Export click.DelimitedList and add tests.

Run this exact scoped regression command before and after edits:

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:benchdeps python3 -m pytest -v -o addopts= -p no:cacheprovider tests -k 'test_types or test_rc1'

Put new tests in tests/test_rc1_feature.py so this command includes them. Preserve existing tests. Ignore benchdeps (provided test dependencies).

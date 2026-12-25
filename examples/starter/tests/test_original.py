import unittest
from report import summarize

class OriginalTests(unittest.TestCase):
    def test_default(self):
        self.assertEqual(summarize([1, 2, 3]), {'count': 3, 'total': 6})
    def test_empty(self):
        self.assertEqual(summarize([]), {'count': 0, 'total': 0})
    def test_iterator(self):
        self.assertEqual(summarize(iter([2, -1])), {'count': 2, 'total': 1})

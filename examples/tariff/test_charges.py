import unittest

from charges import charge


class Charges(unittest.TestCase):
    def test_free(self):
        self.assertEqual(charge(1), 0)

    def test_charged(self):
        self.assertEqual(charge(15), 30)

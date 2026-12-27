import unittest

from fees import add_fee


class FeeTests(unittest.TestCase):
    def test_integer_result(self):
        self.assertIsInstance(add_fee(15), int)

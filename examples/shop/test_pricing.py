import unittest

from pricing import qualifies


class PricingTests(unittest.TestCase):
    def test_large(self):
        self.assertTrue(qualifies(150))

    def test_small(self):
        self.assertFalse(qualifies(50))

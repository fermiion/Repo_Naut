import unittest
from checkout import due


class CartTests(unittest.TestCase):
    def test_marginal_price(self):
        self.assertEqual(due(5) - due(4), 7)

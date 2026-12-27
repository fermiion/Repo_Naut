import unittest

from shipping.rules import free_delivery as eligible


class DeliveryTests(unittest.TestCase):
    def test_below(self):
        self.assertFalse(eligible(499))

    def test_at_limit(self):
        self.assertTrue(eligible(500))

    def test_above(self):
        self.assertTrue(eligible(501))

"""Bounded-batch policy tests, without creating an elevated process."""

import unittest
from tools.run_security_batch import review_numbers


class SecurityBatchTests(unittest.TestCase):
    def test_three_review_numbers_are_sequential(self):
        self.assertEqual(review_numbers(3, 3), [3, 4, 5])

    def test_batch_cannot_start_or_cross_run_eight(self):
        for start, count in ((8, 1), (6, 3), (7, 2), (0, 3), (1, 4)):
            with self.subTest(start=start, count=count), self.assertRaises(ValueError):
                review_numbers(start, count)
        self.assertEqual(review_numbers(5, 3), [5, 6, 7])


if __name__ == "__main__":
    unittest.main()

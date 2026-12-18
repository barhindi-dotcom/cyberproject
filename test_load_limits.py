import unittest
from concurrent.futures import ThreadPoolExecutor

from load_limits import ConnectionLimiter, RateLimiter


class LoadLimitTests(unittest.TestCase):
    def test_request_budget_is_per_account_and_recovers(self):
        limiter = RateLimiter(burst=12, per_second=2)
        for _ in range(12):
            self.assertTrue(limiter.allow("alpha", now=100))
        self.assertFalse(limiter.allow("alpha", now=100))
        self.assertTrue(limiter.allow("beta", now=100))
        self.assertFalse(limiter.allow("alpha", now=100.4))
        self.assertTrue(limiter.allow("alpha", now=100.5))
        self.assertFalse(limiter.allow("alpha", now=100.5))

    def test_source_concurrency_is_limited_and_released(self):
        limiter = ConnectionLimiter(max_active=4, burst=40, per_second=5)
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: limiter.acquire("source-a"), range(12)))
        self.assertEqual(sum(results), 4)
        self.assertTrue(limiter.acquire("source-b"))
        limiter.release("source-a")
        self.assertTrue(limiter.acquire("source-a"))

    def test_concurrent_requests_do_not_exceed_burst(self):
        limiter = RateLimiter(burst=12, per_second=2)
        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(lambda _: limiter.allow(1, now=100), range(50)))
        self.assertEqual(sum(results), 12)

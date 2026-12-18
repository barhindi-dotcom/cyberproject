import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from security_log import SecurityLog


class SecurityLogTests(unittest.TestCase):
    def test_json_lines_are_thread_safe_and_connection_flood_is_limited(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "security.log"
            log = SecurityLog(path)
            try:
                with ThreadPoolExecutor(max_workers=8) as pool:
                    list(pool.map(
                        lambda n: log.record("login_failed", source_ip="127.0.0.1", username=f"user{n}"),
                        range(20),
                    ))
                for _ in range(30):
                    log.record("source_connection_limit", source_ip="127.0.0.1")
            finally:
                log.close()
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            failures = [row for row in rows if row["event"] == "login_failed"]
            self.assertEqual(len(failures), 20)
            self.assertEqual(len({row["username"] for row in failures}), 20)
            self.assertTrue(all(row["timestamp"].endswith("+00:00") for row in rows))
            rejected = [row for row in rows if row["event"] == "source_connection_limit"]
            self.assertLess(len(rejected), 30)
            self.assertGreaterEqual(len(rejected), 1)

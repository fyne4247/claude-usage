import tempfile
import unittest
from pathlib import Path

from account_history import combine


class HistoryTests(unittest.TestCase):
    def test_repeated_refresh_replaces_whole_days_and_preserves_older_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.db"

            def run(rows, remember=True):
                item = {"provider": "openrouter", "chart_rows": rows}
                combine({"providers": [item]}, path, remember=remember)
                return item["chart_rows"]

            old = {"day": "2026-10-01", "model": "a"}
            new = {"day": "2026-11-01", "model": "b"}
            run([old, new, dict(new, model="c")])
            self.assertEqual(run([new]), [old, new])
            self.assertEqual(run([], False), [old, new])
            self.assertEqual(combine({"providers": []}, path)["providers"], [])

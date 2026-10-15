"""Tests for Grok Build local turn-completion ingestion."""

import json
import tempfile
import unittest
from pathlib import Path

from grok_usage import scan_grok
from scanner import get_db, init_db


class TestGrokUsageScan(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.grok_home = self.tmpdir / ".grok"
        self.session_dir = self.grok_home / "sessions" / "%2Ftmp%2FExampleProject" / "session-1"
        self.session_dir.mkdir(parents=True)
        (self.session_dir / "summary.json").write_text(json.dumps({
            "current_model_id": "grok-4.5",
            "reasoning_effort": "high",
        }))
        self.path = self.session_dir / "updates.jsonl"
        self.db_path = self.tmpdir / "usage.db"

    def _turn(self, prompt_id, input_tokens, cached, output, total, cost):
        return {
            "timestamp": 1787226000,
            "method": "_x.ai/session/update",
            "params": {
                "sessionId": "session-1",
                "update": {
                    "sessionUpdate": "turn_completed",
                    "prompt_id": prompt_id,
                    "usage": {
                        "inputTokens": input_tokens,
                        "cachedReadTokens": cached,
                        "outputTokens": output,
                        "reasoningTokens": 4,
                        "totalTokens": total,
                        "costUsdTicks": cost,
                        "modelUsage": {
                            "grok-4.5-build": {
                                "inputTokens": input_tokens,
                                "cachedReadTokens": cached,
                                "outputTokens": output,
                                "reasoningTokens": 4,
                                "totalTokens": total,
                                "costUsdTicks": cost,
                            }
                        },
                    },
                },
            },
        }

    def test_turn_completion_usage_is_incremental(self):
        with self.path.open("w") as f:
            f.write(json.dumps(self._turn("p1", 100, 25, 10, 135, 1234)) + "\n")
            f.write(json.dumps(self._turn("p2", 200, 50, 20, 270, 2345)) + "\n")

        conn = get_db(self.db_path)
        init_db(conn)
        first = scan_grok(conn, self.grok_home, verbose=False)
        self.assertEqual(first["turns"], 2)
        session = conn.execute("SELECT * FROM grok_sessions").fetchone()
        self.assertEqual(session["total_input_tokens"], 300)
        self.assertEqual(session["total_cached_input"], 75)
        self.assertEqual(session["total_output_tokens"], 30)
        self.assertEqual(session["reported_cost_usd_ticks"], 3579)

        skipped = scan_grok(conn, self.grok_home, verbose=False)
        self.assertEqual(skipped["skipped"], 1)
        self.assertEqual(skipped["turns"], 0)

        with self.path.open("a") as f:
            f.write(json.dumps(self._turn("p3", 300, 0, 40, 340, 3456)) + "\n")
        updated = scan_grok(conn, self.grok_home, verbose=False)
        self.assertEqual(updated["turns"], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM grok_usage_events").fetchone()[0], 3)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM all_usage WHERE provider='grok'").fetchone()[0], 3)
        conn.close()


if __name__ == "__main__":
    unittest.main()

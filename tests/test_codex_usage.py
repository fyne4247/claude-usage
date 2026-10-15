"""Tests for Codex rollout ingestion and provider-neutral usage views."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from codex_usage import scan_codex
from scanner import get_db, init_db


class TestCodexUsageScan(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.codex_home = self.tmpdir / ".codex"
        self.rollout = self.codex_home / "sessions" / "2026" / "08" / "19"
        self.rollout.mkdir(parents=True)
        self.path = self.rollout / "rollout-test-thread.jsonl"
        self.db_path = self.tmpdir / "usage.db"

    def tearDown(self):
        self.db_path.unlink(missing_ok=True)

    def _record(self, payload, timestamp="2026-08-19T12:00:00Z", record_type=None):
        return {
            "timestamp": timestamp,
            "type": record_type or "event_msg",
            "payload": payload,
        }

    def _token_count(self, input_tokens, cached, output, total, line_no,
                     cache_write=0):
        return self._record({
            "type": "token_count",
            "info": {
                # The cumulative total is deliberately much larger than the
                # delta to prove the scanner uses last_token_usage.
                "total_token_usage": {"total_tokens": total + 10000},
                "last_token_usage": {
                    "input_tokens": input_tokens,
                    "cached_input_tokens": cached,
                    "cache_write_input_tokens": cache_write,
                    "output_tokens": output,
                    "reasoning_output_tokens": 2,
                    "total_tokens": total,
                },
            },
            "rate_limits": {
                "plan_type": "plus",
                "primary": {
                    "used_percent": 42.0,
                    "window_minutes": 10080,
                    "resets_at": 1787226169,
                },
            },
        })

    def _write_initial(self):
        records = [
            self._record({
                "id": "thread-1", "session_id": "thread-1",
                "cwd": "/Users/fish4247/ExampleProject",
                "source": "cli", "cli_version": "0.148.0",
            }, record_type="session_meta"),
            self._record({
                "turn_id": "turn-1", "model": "gpt-5.6-luna",
                "effort": "high", "cwd": "/Users/fish4247/ExampleProject",
            }, record_type="turn_context"),
            self._token_count(100, 25, 10, 135, 3),
            self._token_count(200, 50, 20, 270, 4),
        ]
        with self.path.open("w") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

    def test_uses_last_usage_delta_and_is_incremental(self):
        self._write_initial()
        conn = get_db(self.db_path)
        init_db(conn)

        first = scan_codex(conn, self.codex_home, verbose=False)
        self.assertEqual(first["turns"], 2)
        self.assertEqual(first["new"], 1)
        session = conn.execute(
            "SELECT * FROM codex_sessions WHERE session_id='thread-1'"
        ).fetchone()
        self.assertEqual(session["total_input_tokens"], 300)
        self.assertEqual(session["total_cached_input"], 75)
        self.assertEqual(session["total_output_tokens"], 30)
        self.assertEqual(session["total_tokens"], 405)
        self.assertEqual(session["turn_count"], 2)

        skipped = scan_codex(conn, self.codex_home, verbose=False)
        self.assertEqual(skipped["skipped"], 1)
        self.assertEqual(skipped["turns"], 0)

        with self.path.open("a") as f:
            f.write(json.dumps(self._record({
                "turn_id": "turn-2", "model": "gpt-5.6-sol", "effort": "medium",
            }, record_type="turn_context")) + "\n")
            f.write(json.dumps(self._token_count(300, 0, 40, 340, 6)) + "\n")

        updated = scan_codex(conn, self.codex_home, verbose=False)
        self.assertEqual(updated["updated"], 1)
        self.assertEqual(updated["turns"], 1)
        session = conn.execute(
            "SELECT * FROM codex_sessions WHERE session_id='thread-1'"
        ).fetchone()
        self.assertEqual(session["total_input_tokens"], 600)
        self.assertEqual(session["total_tokens"], 745)
        self.assertEqual(session["model"], "gpt-5.6-sol")
        usage = conn.execute(
            """SELECT SUM(input_tokens) AS input,
                      SUM(cache_read_tokens) AS cache_read,
                      SUM(output_tokens) AS output
               FROM all_usage"""
        ).fetchone()
        # Provider-neutral views expose disjoint buckets. Codex's native input
        # field includes cached input, so only 600 - 75 is ordinary input.
        self.assertEqual(usage["input"], 525)
        self.assertEqual(usage["cache_read"], 75)
        self.assertEqual(usage["output"], 70)
        session_view = conn.execute(
            "SELECT total_input_tokens FROM all_sessions WHERE session_id='thread-1'"
        ).fetchone()
        self.assertEqual(session_view["total_input_tokens"], 525)
        conn.close()

    def test_replayed_turn_history_is_imported_only_once(self):
        self._write_initial()
        replay_path = self.rollout / "zz-replayed-thread.jsonl"
        records = [
            self._record({
                "id": "thread-2", "session_id": "thread-2",
                "cwd": "/Users/fish4247/ExampleProject",
                "source": "vscode", "cli_version": "0.148.0",
            }, record_type="session_meta"),
            self._record({
                # Codex preserves turn UUIDs when it copies prior history into
                # a resumed/forked rollout.
                "turn_id": "turn-1", "model": "gpt-5.6-luna",
                "effort": "high", "cwd": "/Users/fish4247/ExampleProject",
            }, record_type="turn_context"),
            self._token_count(100, 25, 10, 135, 3),
            self._token_count(200, 50, 20, 270, 4),
        ]
        with replay_path.open("w") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        conn = get_db(self.db_path)
        init_db(conn)
        result = scan_codex(conn, self.codex_home, verbose=False)

        self.assertEqual(result["turns"], 2)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM codex_usage_events").fetchone()[0],
            2,
        )
        totals = conn.execute(
            "SELECT SUM(input_tokens), SUM(cached_input_tokens) "
            "FROM codex_usage_events"
        ).fetchone()
        self.assertEqual(tuple(totals), (300, 75))
        conn.close()

    def test_repeated_usage_checkpoint_and_empty_usage_are_not_turns(self):
        self._write_initial()
        with self.path.open("a") as f:
            # A rate-limit refresh can repeat last_token_usage unchanged.
            f.write(json.dumps(self._token_count(200, 50, 20, 270, 5)) + "\n")
            # Some synthetic/imported records carry only total_tokens. They do
            # not provide billable components and must not inflate turn count.
            f.write(json.dumps(self._record({
                "type": "token_count",
                "info": {
                    "total_token_usage": {"total_tokens": 12345},
                    "last_token_usage": {"total_tokens": 12345},
                },
            })) + "\n")

        conn = get_db(self.db_path)
        init_db(conn)
        result = scan_codex(conn, self.codex_home, verbose=False)

        self.assertEqual(result["turns"], 2)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM codex_usage_events").fetchone()[0],
            2,
        )
        conn.close()

    def test_latest_rate_limit_is_available(self):
        self._write_initial()
        conn = get_db(self.db_path)
        init_db(conn)
        scan_codex(conn, self.codex_home, verbose=False)
        row = conn.execute(
            "SELECT plan_type, used_percent, resets_at FROM codex_rate_limits"
        ).fetchone()
        self.assertEqual(row["plan_type"], "plus")
        self.assertEqual(row["used_percent"], 42.0)
        self.assertEqual(row["resets_at"], 1787226169)
        conn.close()

    def test_cache_read_and_write_are_subsets_of_codex_input(self):
        records = [
            self._record({
                "id": "thread-1", "session_id": "thread-1",
                "cwd": "/Users/fish4247/ExampleProject",
                "source": "cli", "cli_version": "0.148.0",
            }, record_type="session_meta"),
            self._record({
                "turn_id": "turn-1", "model": "gpt-5.6-sol",
                "effort": "high",
            }, record_type="turn_context"),
            self._token_count(100, 20, 10, 110, 3, cache_write=30),
        ]
        with self.path.open("w") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        conn = get_db(self.db_path)
        init_db(conn)
        scan_codex(conn, self.codex_home, verbose=False)
        row = conn.execute("""
            SELECT input_tokens, cache_read_tokens,
                   cache_creation_tokens, output_tokens
            FROM all_usage
        """).fetchone()
        self.assertEqual(tuple(row), (50, 20, 30, 10))
        self.assertEqual(sum(row), 110)
        conn.close()


if __name__ == "__main__":
    unittest.main()

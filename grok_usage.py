"""Incrementally read Grok Build's local session usage records.

Grok Build stores ACP session updates under ``$GROK_HOME/sessions``. Recent
sessions emit ``_x.ai/session/update`` records with a ``turn_completed``
payload containing per-turn token counts and, when xAI reports it, the exact
server cost in integer ticks. Older sessions may only contain context-token
metadata; those records are intentionally ignored rather than presented as
precise billing data.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from scanner import project_name_from_cwd


GROK_HOME = Path(os.environ.get("GROK_HOME", Path.home() / ".grok"))


def init_grok_db(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS grok_files (
            source_path      TEXT PRIMARY KEY,
            byte_offset      INTEGER NOT NULL DEFAULT 0,
            line_count       INTEGER NOT NULL DEFAULT 0,
            mtime            REAL NOT NULL DEFAULT 0,
            session_id       TEXT,
            cwd              TEXT,
            model            TEXT,
            reasoning_effort TEXT
        );

        CREATE TABLE IF NOT EXISTS grok_usage_events (
            source_path             TEXT NOT NULL,
            prompt_id               TEXT NOT NULL,
            line_number             INTEGER NOT NULL,
            session_id              TEXT NOT NULL,
            timestamp               TEXT,
            model                   TEXT,
            input_tokens            INTEGER NOT NULL DEFAULT 0,
            cached_input_tokens     INTEGER NOT NULL DEFAULT 0,
            cache_write_input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens           INTEGER NOT NULL DEFAULT 0,
            reasoning_output_tokens INTEGER NOT NULL DEFAULT 0,
            total_tokens            INTEGER NOT NULL DEFAULT 0,
            cost_usd_ticks          INTEGER,
            usage_is_incomplete     INTEGER NOT NULL DEFAULT 0,
            cwd                     TEXT,
            PRIMARY KEY (source_path, prompt_id, model)
        );

        CREATE TABLE IF NOT EXISTS grok_sessions (
            session_id               TEXT PRIMARY KEY,
            project_name             TEXT,
            cwd                      TEXT,
            first_timestamp          TEXT,
            last_timestamp           TEXT,
            model                    TEXT,
            reasoning_effort         TEXT,
            total_input_tokens       INTEGER NOT NULL DEFAULT 0,
            total_cached_input       INTEGER NOT NULL DEFAULT 0,
            total_cache_write_input  INTEGER NOT NULL DEFAULT 0,
            total_output_tokens      INTEGER NOT NULL DEFAULT 0,
            total_reasoning_output   INTEGER NOT NULL DEFAULT 0,
            total_tokens             INTEGER NOT NULL DEFAULT 0,
            reported_cost_usd_ticks  INTEGER,
            turn_count               INTEGER NOT NULL DEFAULT 0
        );

        CREATE INDEX IF NOT EXISTS idx_grok_events_timestamp
            ON grok_usage_events(timestamp);
        CREATE INDEX IF NOT EXISTS idx_grok_events_model
            ON grok_usage_events(model);
    """)


def _json_object(value):
    return value if isinstance(value, dict) else {}


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _text(value):
    return value if isinstance(value, str) else ""


def _timestamp(value):
    """Normalize Grok's seconds/milliseconds timestamps to ISO-8601."""
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 10_000_000_000 else value
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return ""
    return _text(value)


def _session_metadata(updates_path):
    """Derive session id/cwd/model metadata without reading message content."""
    session_dir = updates_path.parent
    session_id = session_dir.name
    cwd = ""
    # The directory immediately above the session id is a percent-encoded cwd.
    if session_dir.parent.name and session_dir.parent.name != "sessions":
        decoded = unquote(session_dir.parent.name)
        if decoded.startswith("/"):
            cwd = decoded

    model = ""
    effort = ""
    summary = session_dir / "summary.json"
    try:
        data = json.loads(summary.read_text(encoding="utf-8"))
        model = _text(data.get("current_model_id"))
        effort = _text(data.get("reasoning_effort"))
    except (OSError, ValueError, TypeError):
        pass
    return session_id, cwd, model, effort


def _iter_update_files(grok_home):
    root = Path(grok_home) / "sessions"
    if not root.exists():
        return []
    return sorted(root.rglob("updates.jsonl"))


def _upsert_session_summaries(conn):
    rows = conn.execute("""
        SELECT session_id,
               MIN(timestamp) AS first_timestamp,
               MAX(timestamp) AS last_timestamp,
               SUM(input_tokens) AS input_tokens,
               SUM(cached_input_tokens) AS cached_input,
               SUM(cache_write_input_tokens) AS cache_write,
               SUM(output_tokens) AS output_tokens,
               SUM(reasoning_output_tokens) AS reasoning_output,
               SUM(total_tokens) AS total_tokens,
               SUM(cost_usd_ticks) AS cost_ticks,
               COUNT(DISTINCT prompt_id) AS turn_count
        FROM grok_usage_events
        GROUP BY session_id
    """).fetchall()

    live_ids = {r["session_id"] for r in rows}
    if live_ids:
        placeholders = ",".join("?" for _ in live_ids)
        conn.execute(
            f"DELETE FROM grok_sessions WHERE session_id NOT IN ({placeholders})",
            tuple(live_ids),
        )
    else:
        conn.execute("DELETE FROM grok_sessions")

    for r in rows:
        meta = conn.execute("""
            SELECT cwd, model, reasoning_effort
            FROM grok_files
            WHERE session_id = ?
            ORDER BY mtime DESC
            LIMIT 1
        """, (r["session_id"],)).fetchone()
        cwd = (meta["cwd"] if meta else "") or ""
        model = (meta["model"] if meta else "") or ""
        effort = (meta["reasoning_effort"] if meta else "") or ""
        conn.execute("""
            INSERT INTO grok_sessions (
                session_id, project_name, cwd, first_timestamp, last_timestamp,
                model, reasoning_effort, total_input_tokens, total_cached_input,
                total_cache_write_input, total_output_tokens,
                total_reasoning_output, total_tokens, reported_cost_usd_ticks,
                turn_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                project_name = excluded.project_name,
                cwd = excluded.cwd,
                first_timestamp = excluded.first_timestamp,
                last_timestamp = excluded.last_timestamp,
                model = excluded.model,
                reasoning_effort = excluded.reasoning_effort,
                total_input_tokens = excluded.total_input_tokens,
                total_cached_input = excluded.total_cached_input,
                total_cache_write_input = excluded.total_cache_write_input,
                total_output_tokens = excluded.total_output_tokens,
                total_reasoning_output = excluded.total_reasoning_output,
                total_tokens = excluded.total_tokens,
                reported_cost_usd_ticks = excluded.reported_cost_usd_ticks,
                turn_count = excluded.turn_count
        """, (
            _text(r["session_id"]), project_name_from_cwd(cwd), _text(cwd),
            _text(r["first_timestamp"] or ""), _text(r["last_timestamp"] or ""),
            _text(model), _text(effort), r["input_tokens"] or 0,
            r["cached_input"] or 0, r["cache_write"] or 0,
            r["output_tokens"] or 0, r["reasoning_output"] or 0,
            r["total_tokens"] or 0, r["cost_ticks"], r["turn_count"] or 0,
        ))


def scan_grok(conn, grok_home=GROK_HOME, verbose=True):
    """Incrementally scan Grok Build session updates into ``conn``."""
    init_grok_db(conn)
    files = _iter_update_files(grok_home)
    new_files = updated_files = skipped_files = added_events = 0

    for filepath in files:
        path = str(filepath)
        try:
            stat = filepath.stat()
        except OSError:
            continue
        row = conn.execute(
            "SELECT * FROM grok_files WHERE source_path = ?", (path,)
        ).fetchone()

        if row and abs((row["mtime"] or 0) - stat.st_mtime) < 0.01 and stat.st_size <= row["byte_offset"]:
            skipped_files += 1
            continue

        full_read = row is None or stat.st_size < (row["byte_offset"] if row else 0)
        if row and stat.st_size == row["byte_offset"] and abs((row["mtime"] or 0) - stat.st_mtime) >= 0.01:
            full_read = True

        session_id, cwd, model, effort = _session_metadata(filepath)
        if row and not full_read:
            offset = row["byte_offset"]
            line_count = row["line_count"]
            session_id = row["session_id"] or session_id
            cwd = row["cwd"] or cwd
            model = row["model"] or model
            effort = row["reasoning_effort"] or effort
        else:
            offset = 0
            line_count = 0
            conn.execute("DELETE FROM grok_usage_events WHERE source_path = ?", (path,))

        if verbose:
            print(f"  [{'NEW' if row is None else 'UPD'}] Grok {filepath}")

        with filepath.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            while True:
                line_start = handle.tell()
                raw = handle.readline()
                if not raw:
                    break
                line_count += 1
                try:
                    record = json.loads(raw)
                except json.JSONDecodeError:
                    if not raw.endswith("\n"):
                        handle.seek(line_start)
                        line_count -= 1
                        break
                    continue

                params = _json_object(record.get("params"))
                update = _json_object(params.get("update"))
                if update.get("sessionUpdate") != "turn_completed":
                    continue
                usage = _json_object(update.get("usage"))
                if not usage:
                    continue

                prompt_id = _text(update.get("prompt_id")) or f"line-{line_count}"
                event_timestamp = _timestamp(record.get("timestamp"))
                event_session = _text(params.get("sessionId")) or session_id
                model_usage = _json_object(usage.get("modelUsage"))
                if not model_usage:
                    model_usage = {model or "grok-build": usage}

                for event_model, model_data in model_usage.items():
                    model_data = _json_object(model_data)
                    key_exists = conn.execute("""
                        SELECT 1 FROM grok_usage_events
                        WHERE source_path = ? AND prompt_id = ? AND model = ?
                    """, (path, prompt_id, _text(event_model))).fetchone()
                    conn.execute("""
                        INSERT OR REPLACE INTO grok_usage_events (
                            source_path, prompt_id, line_number, session_id,
                            timestamp, model, input_tokens, cached_input_tokens,
                            cache_write_input_tokens, output_tokens,
                            reasoning_output_tokens, total_tokens,
                            cost_usd_ticks, usage_is_incomplete, cwd
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        path, prompt_id, line_count, event_session, event_timestamp,
                        _text(event_model), _int(model_data.get("inputTokens")),
                        _int(model_data.get("cachedReadTokens")),
                        _int(model_data.get("cacheCreationTokens")),
                        _int(model_data.get("outputTokens")),
                        _int(model_data.get("reasoningTokens")),
                        _int(model_data.get("totalTokens")),
                        model_data.get("costUsdTicks"),
                        1 if usage.get("usage_is_incomplete") else 0,
                        _text(cwd),
                    ))
                    if not key_exists:
                        added_events += 1

            new_offset = handle.tell()

        conn.execute("""
            INSERT INTO grok_files (
                source_path, byte_offset, line_count, mtime, session_id,
                cwd, model, reasoning_effort
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_path) DO UPDATE SET
                byte_offset = excluded.byte_offset,
                line_count = excluded.line_count,
                mtime = excluded.mtime,
                session_id = excluded.session_id,
                cwd = excluded.cwd,
                model = excluded.model,
                reasoning_effort = excluded.reasoning_effort
        """, (path, new_offset, line_count, stat.st_mtime, session_id,
              cwd, model, effort))
        if row is None:
            new_files += 1
        else:
            updated_files += 1

    _upsert_session_summaries(conn)
    conn.commit()
    return {
        "new": new_files,
        "updated": updated_files,
        "skipped": skipped_files,
        "turns": added_events,
        "sessions": conn.execute("SELECT COUNT(*) FROM grok_sessions").fetchone()[0],
    }

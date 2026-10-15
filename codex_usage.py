"""Incrementally read Codex's local rollout/token history.

Codex writes append-only rollout JSONL files under ``~/.codex/sessions`` and
``~/.codex/archived_sessions``.  The token_count events contain cumulative
usage plus a ``last_token_usage`` delta.  We store the delta, never the
cumulative total, so repeated scans do not double-count context tokens.
"""

import json
import os
import sqlite3
from pathlib import Path

from scanner import project_name_from_cwd


CODEX_HOME = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))


def init_codex_db(conn):
    """Create the Codex tables used by the shared usage database."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS codex_files (
            source_path      TEXT PRIMARY KEY,
            byte_offset      INTEGER NOT NULL DEFAULT 0,
            line_count       INTEGER NOT NULL DEFAULT 0,
            mtime            REAL NOT NULL DEFAULT 0,
            session_id       TEXT,
            cwd              TEXT,
            model            TEXT,
            reasoning_effort TEXT,
            turn_id          TEXT,
            source           TEXT,
            cli_version      TEXT
        );

        CREATE TABLE IF NOT EXISTS codex_usage_events (
            source_path              TEXT NOT NULL,
            line_number              INTEGER NOT NULL,
            event_key                TEXT NOT NULL DEFAULT '',
            session_id               TEXT NOT NULL,
            timestamp                TEXT,
            model                    TEXT,
            reasoning_effort         TEXT,
            turn_id                  TEXT,
            input_tokens             INTEGER NOT NULL DEFAULT 0,
            cached_input_tokens      INTEGER NOT NULL DEFAULT 0,
            cache_write_input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens            INTEGER NOT NULL DEFAULT 0,
            reasoning_output_tokens  INTEGER NOT NULL DEFAULT 0,
            total_tokens             INTEGER NOT NULL DEFAULT 0,
            cwd                      TEXT,
            PRIMARY KEY (source_path, line_number)
        );

        CREATE TABLE IF NOT EXISTS codex_meta (
            key   TEXT PRIMARY KEY,
            value TEXT
        );

        CREATE TABLE IF NOT EXISTS codex_rate_limits (
            source_path   TEXT NOT NULL,
            line_number   INTEGER NOT NULL,
            timestamp     TEXT,
            plan_type     TEXT,
            used_percent  REAL,
            window_minutes INTEGER,
            resets_at     INTEGER,
            PRIMARY KEY (source_path, line_number)
        );

        CREATE TABLE IF NOT EXISTS codex_sessions (
            session_id               TEXT PRIMARY KEY,
            project_name             TEXT,
            cwd                      TEXT,
            first_timestamp          TEXT,
            last_timestamp           TEXT,
            model                    TEXT,
            reasoning_effort         TEXT,
            source                   TEXT,
            cli_version              TEXT,
            total_input_tokens       INTEGER NOT NULL DEFAULT 0,
            total_cached_input       INTEGER NOT NULL DEFAULT 0,
            total_cache_write_input  INTEGER NOT NULL DEFAULT 0,
            total_output_tokens      INTEGER NOT NULL DEFAULT 0,
            total_reasoning_output   INTEGER NOT NULL DEFAULT 0,
            total_tokens             INTEGER NOT NULL DEFAULT 0,
            turn_count               INTEGER NOT NULL DEFAULT 0
        );

        CREATE INDEX IF NOT EXISTS idx_codex_events_timestamp
            ON codex_usage_events(timestamp);
        CREATE INDEX IF NOT EXISTS idx_codex_events_model
            ON codex_usage_events(model);
    """)

    # event_key was added after the initial Codex integration.  It identifies
    # the same model call when Codex copies an earlier rollout into a resumed or
    # forked task.  The one-time rebuild is performed by scan_codex(), where the
    # source JSONL is available, rather than here (read-only commands also call
    # init_codex_db and must not temporarily erase their Codex totals).
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(codex_usage_events)")
    }
    if "event_key" not in columns:
        conn.execute(
            "ALTER TABLE codex_usage_events "
            "ADD COLUMN event_key TEXT NOT NULL DEFAULT ''"
        )
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_codex_events_event_key
        ON codex_usage_events(event_key)
        WHERE event_key != ''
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


def _event_key(turn_id, cumulative_usage):
    """Return a stable identity for one Codex model call.

    Codex can replay a completed turn's rollout records into another file when
    a task is resumed or forked.  The replay preserves both the turn UUID and
    cumulative usage checkpoint, so their combination deduplicates copied
    history without collapsing multiple model calls within one turn.
    """
    if not turn_id or not cumulative_usage:
        return ""
    fields = (
        "input_tokens", "cached_input_tokens", "cache_write_input_tokens",
        "output_tokens", "reasoning_output_tokens", "total_tokens",
    )
    checkpoint = ",".join(str(_int(cumulative_usage.get(k))) for k in fields)
    return f"{turn_id}|{checkpoint}"


def _session_id_from_path(filepath):
    # Rollout filenames end in the thread UUID.  Session metadata normally
    # supplies the authoritative value; this fallback keeps malformed/partial
    # files useful during an interrupted write.
    stem = filepath.stem
    return stem[8:] if stem.startswith("rollout-") else stem


def _iter_rollouts(codex_home):
    roots = [Path(codex_home) / "sessions", Path(codex_home) / "archived_sessions"]
    files = []
    for root in roots:
        if root.exists():
            files.extend(root.rglob("*.jsonl"))
    # A copied rollout should be scanned after the original so the retained
    # event keeps its original timestamp/session attribution.  The timestamp is
    # embedded at the start of every rollout filename, independent of whether
    # the file is live or archived.
    return sorted(set(files), key=lambda path: (path.name, str(path)))


def _upsert_session_summaries(conn):
    """Recompute Codex session totals from stored delta events."""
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
               COUNT(*) AS turn_count
        FROM codex_usage_events
        GROUP BY session_id
    """).fetchall()

    live_ids = {r["session_id"] for r in rows}
    if live_ids:
        placeholders = ",".join("?" for _ in live_ids)
        conn.execute(
            f"DELETE FROM codex_sessions WHERE session_id NOT IN ({placeholders})",
            tuple(live_ids),
        )
    else:
        conn.execute("DELETE FROM codex_sessions")

    for r in rows:
        meta = conn.execute("""
            SELECT cwd, source, cli_version, model, reasoning_effort
            FROM codex_files
            WHERE session_id = ?
            ORDER BY mtime DESC
            LIMIT 1
        """, (r["session_id"],)).fetchone()
        cwd = (meta["cwd"] if meta else "") or ""
        model = (meta["model"] if meta else "") or ""
        effort = (meta["reasoning_effort"] if meta else "") or ""
        conn.execute("""
            INSERT INTO codex_sessions (
                session_id, project_name, cwd, first_timestamp, last_timestamp,
                model, reasoning_effort, source, cli_version,
                total_input_tokens, total_cached_input, total_cache_write_input,
                total_output_tokens, total_reasoning_output, total_tokens,
                turn_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                project_name = excluded.project_name,
                cwd = excluded.cwd,
                first_timestamp = excluded.first_timestamp,
                last_timestamp = excluded.last_timestamp,
                model = excluded.model,
                reasoning_effort = excluded.reasoning_effort,
                source = excluded.source,
                cli_version = excluded.cli_version,
                total_input_tokens = excluded.total_input_tokens,
                total_cached_input = excluded.total_cached_input,
                total_cache_write_input = excluded.total_cache_write_input,
                total_output_tokens = excluded.total_output_tokens,
                total_reasoning_output = excluded.total_reasoning_output,
                total_tokens = excluded.total_tokens,
                turn_count = excluded.turn_count
        """, (
            _text(r["session_id"]), project_name_from_cwd(cwd), _text(cwd),
            _text(r["first_timestamp"] or ""), _text(r["last_timestamp"] or ""),
            _text(model), _text(effort),
            _text(meta["source"] if meta else ""),
            _text(meta["cli_version"] if meta else ""),
            r["input_tokens"] or 0, r["cached_input"] or 0,
            r["cache_write"] or 0, r["output_tokens"] or 0,
            r["reasoning_output"] or 0, r["total_tokens"] or 0,
            r["turn_count"] or 0,
        ))


def scan_codex(conn, codex_home=CODEX_HOME, verbose=True):
    """Incrementally scan local Codex rollout files into ``conn``."""
    init_codex_db(conn)

    # Version 1 adds stable cross-rollout event identities.  Rebuild once from
    # the durable JSONL source so rows imported by older versions receive keys
    # and copied history already present in the DB is removed.
    schema_version = conn.execute(
        "SELECT value FROM codex_meta WHERE key = 'event_key_version'"
    ).fetchone()
    if schema_version is None or schema_version[0] != "1":
        conn.execute("DELETE FROM codex_usage_events")
        conn.execute("DELETE FROM codex_rate_limits")
        conn.execute("DELETE FROM codex_sessions")
        conn.execute("DELETE FROM codex_files")
        conn.execute("""
            INSERT INTO codex_meta (key, value) VALUES ('event_key_version', '1')
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """)
        conn.commit()

    files = _iter_rollouts(codex_home)
    new_files = updated_files = skipped_files = added_events = 0

    for filepath in files:
        path = str(filepath)
        try:
            stat = filepath.stat()
        except OSError:
            continue
        row = conn.execute(
            "SELECT * FROM codex_files WHERE source_path = ?", (path,)
        ).fetchone()

        if row and abs((row["mtime"] or 0) - stat.st_mtime) < 0.01 and stat.st_size <= row["byte_offset"]:
            skipped_files += 1
            continue

        full_read = row is None or stat.st_size < (row["byte_offset"] if row else 0)
        if row and stat.st_size == row["byte_offset"] and abs((row["mtime"] or 0) - stat.st_mtime) >= 0.01:
            full_read = True
        if full_read:
            conn.execute("DELETE FROM codex_usage_events WHERE source_path = ?", (path,))
            conn.execute("DELETE FROM codex_rate_limits WHERE source_path = ?", (path,))
            offset = 0
            line_count = 0
            session_id = cwd = model = effort = turn_id = source = cli_version = ""
        else:
            offset = row["byte_offset"]
            line_count = row["line_count"]
            session_id = row["session_id"] or ""
            cwd = row["cwd"] or ""
            model = row["model"] or ""
            effort = row["reasoning_effort"] or ""
            turn_id = row["turn_id"] or ""
            source = row["source"] or ""
            cli_version = row["cli_version"] or ""

        if verbose:
            print(f"  [{'NEW' if row is None else 'UPD'}] Codex {filepath}")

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
                    # Codex can be observed while it is still writing the
                    # final line. Leave that partial line for the next scan.
                    if not raw.endswith("\n"):
                        handle.seek(line_start)
                        line_count -= 1
                        break
                    continue

                payload = _json_object(record.get("payload"))
                record_type = record.get("type")
                payload_type = payload.get("type")
                timestamp = _text(record.get("timestamp"))

                if record_type == "session_meta":
                    session_id = _text(payload.get("session_id") or payload.get("id")) or session_id
                    cwd = _text(payload.get("cwd")) or cwd
                    source = _text(payload.get("source")) or source
                    cli_version = _text(payload.get("cli_version")) or cli_version
                elif record_type == "turn_context":
                    turn_id = _text(payload.get("turn_id")) or turn_id
                    model = _text(payload.get("model")) or model
                    effort = _text(payload.get("effort")) or effort
                    cwd = _text(payload.get("cwd")) or cwd
                elif record_type == "event_msg" and payload_type == "token_count":
                    info = _json_object(payload.get("info"))
                    usage = _json_object(info.get("last_token_usage"))
                    cumulative = _json_object(info.get("total_token_usage"))
                    total = _int(usage.get("total_tokens"))
                    if not session_id:
                        session_id = _session_id_from_path(filepath)
                    component_fields = (
                        "input_tokens", "cached_input_tokens",
                        "cache_write_input_tokens", "output_tokens",
                        "reasoning_output_tokens",
                    )
                    has_components = any(
                        _int(usage.get(k)) for k in component_fields
                    )
                    if has_components:
                        cursor = conn.execute("""
                            INSERT OR IGNORE INTO codex_usage_events (
                                source_path, line_number, event_key, session_id,
                                timestamp, model, reasoning_effort, turn_id,
                                input_tokens, cached_input_tokens,
                                cache_write_input_tokens, output_tokens,
                                reasoning_output_tokens, total_tokens, cwd
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            path, line_count, _event_key(turn_id, cumulative),
                            _text(session_id), timestamp, _text(model),
                            _text(effort), _text(turn_id),
                            _int(usage.get("input_tokens")),
                            _int(usage.get("cached_input_tokens")),
                            _int(usage.get("cache_write_input_tokens")),
                            _int(usage.get("output_tokens")),
                            _int(usage.get("reasoning_output_tokens")), total,
                            _text(cwd),
                        ))
                        added_events += cursor.rowcount
                    limits = _json_object(payload.get("rate_limits"))
                    primary = _json_object(limits.get("primary"))
                    if primary or limits.get("plan_type"):
                        conn.execute("""
                            INSERT OR REPLACE INTO codex_rate_limits (
                                source_path, line_number, timestamp, plan_type,
                                used_percent, window_minutes, resets_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """, (
                            path, line_count, timestamp, _text(limits.get("plan_type")),
                            primary.get("used_percent"), primary.get("window_minutes"),
                            primary.get("resets_at"),
                        ))

            new_offset = handle.tell()

        conn.execute("""
            INSERT INTO codex_files (
                source_path, byte_offset, line_count, mtime, session_id, cwd,
                model, reasoning_effort, turn_id, source, cli_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_path) DO UPDATE SET
                byte_offset = excluded.byte_offset,
                line_count = excluded.line_count,
                mtime = excluded.mtime,
                session_id = excluded.session_id,
                cwd = excluded.cwd,
                model = excluded.model,
                reasoning_effort = excluded.reasoning_effort,
                turn_id = excluded.turn_id,
                source = excluded.source,
                cli_version = excluded.cli_version
        """, (
            path, new_offset, line_count, stat.st_mtime, _text(session_id), _text(cwd),
            _text(model), _text(effort), _text(turn_id), _text(source), _text(cli_version),
        ))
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
        "sessions": conn.execute("SELECT COUNT(*) FROM codex_sessions").fetchone()[0],
    }

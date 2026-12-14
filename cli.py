"""
cli.py - Command-line interface for the Claude Code usage dashboard.

Commands:
  scan      - Scan JSONL files and update the database
  today     - Print today's usage summary
  stats     - Print all-time usage statistics
  dashboard - Scan + open browser + start dashboard server
"""

import os
import sys
import sqlite3
from pathlib import Path
from datetime import datetime, date, timedelta, timezone

from scanner import VERSION, CODEX_DIR, GROK_DIR

DB_PATH = Path(os.environ.get("CLAUDE_USAGE_DB", Path.home() / ".claude" / "usage.db"))

# Standard API rates per million tokens — Anthropic, DeepSeek, OpenAI, and xAI API estimates
# Request-level adjustments are applied in turn_cost.
# DeepSeek: https://api-docs.deepseek.com/quick_start/pricing/
PRICING = {
    "gpt-6.3-astra": {"input": 8, "output": 40, "cache_read": 0.4, "cache_write": 10},
    "claude-mythos-5-2": {"input": 8, "output": 40, "cache_read": 0.2, "cache_write": 10},
    "claude-mythos-5-1": {"input": 10, "output": 50, "cache_read": 0.25, "cache_write": 12.5},
    "deepseek-flash": {"input": 0.15, "output": 0.6, "cache_read": 0.003, "cache_write": 0.15},
    "deepseek-pro": {"input": 0.66, "output": 1.98, "cache_read": 0.022, "cache_write": 0.66},
    "deepseek-v4.1-flash": {"input": 0.15, "output": 0.6, "cache_read": 0.003, "cache_write": 0.15},
    "grok-4.6": {"input": 2, "output": 6, "cache_read": 0.5, "cache_write": 0},
    "grok-4.7": {"input": 2, "output": 6, "cache_read": 0.5, "cache_write": 0},
    "gpt-5.6-sol": {"input": 5, "output": 30, "cache_read": 0.5, "cache_write": 6.25},
    "claude-fable-5-2": {"input": 8, "output": 40, "cache_read": 0.2, "cache_write": 10},
    "claude-fable-5-1": {"input": 10, "output": 50, "cache_read": 0.25, "cache_write": 12.5},
    "claude-opus-5-5": {"input": 4, "output": 20, "cache_read": 0.2, "cache_write": 5},
    "claude-opus-5": {"input": 5, "output": 25, "cache_read": 0.5, "cache_write": 6.25},
    "claude-sonnet-5-5": {"input": 2, "output": 10, "cache_read": 0.1, "cache_write": 2.5},
    "claude-sonnet-5": {"input": 2, "output": 10, "cache_read": 0.2, "cache_write": 2.5},
    "claude-haiku-5-5": {"input": 0.1, "output": 0.5, "cache_read": 0.01, "cache_write": 0.125},
    # Fable / Mythos — Anthropic's most capable class, priced at 2x Opus.
    # (Mythos 5 shares Fable 5's pricing; Project-Glasswing access only.)
    "claude-fable-5":    {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "claude-mythos-5":   {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "claude-opus-4-8":   {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-7":   {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-6":   {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-5":   {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-sonnet-4-7": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-4-5": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-haiku-4-7":  {"input": 1.00, "output":  5.00, "cache_read": 0.10, "cache_write": 1.25},
    "claude-haiku-4-6":  {"input": 1.00, "output":  5.00, "cache_read": 0.10, "cache_write": 1.25},
    "claude-haiku-4-5":  {"input": 1.00, "output":  5.00, "cache_read": 0.10, "cache_write": 1.25},
    # DeepSeek V4 — cache miss = input, cache hit = cache_read.
    # No separate cache-write rate; map cache_write to cache-miss (input).
    # Peak-valley: 2× all items during peak hours (see deepseek_is_peak).
    "deepseek-v4-pro": {"input": 0.66, "output": 1.98, "cache_read": 0.022, "cache_write": 0.66},
    "deepseek-v4-flash": {"input": 0.15, "output": 0.6, "cache_read": 0.003, "cache_write": 0.15},
    # Legacy names (deprecated 2026-07-24) → flash rates.
    "deepseek-chat":     {"input": 0.14,   "output": 0.28, "cache_read": 0.0028,   "cache_write": 0.14},
    "deepseek-reasoner": {"input": 0.14,   "output": 0.28, "cache_read": 0.0028,   "cache_write": 0.14},
    # OpenAI current Standard short-context rates.
    "gpt-6.2-astra": {"input": 8, "output": 40, "cache_read": 0.4, "cache_write": 10},
    "gpt-6.2-sol": {"input": 2, "output": 10, "cache_read": 0.1, "cache_write": 2.5},
    "gpt-6.1-sol": {"input": 2, "output": 10, "cache_read": 0.1, "cache_write": 2.5},
    "gpt-6.1-terra": {"input": 1, "output": 5, "cache_read": 0.05, "cache_write": 1.25},
    "gpt-6-sol": {"input": 2, "output": 10, "cache_read": 0.2, "cache_write": 2.5},
    "gpt-6-luna": {"input": 0.1, "output": 0.5, "cache_read": 0.01, "cache_write": 0.125},
    "gpt-6-astra":       {"input": 10.00,  "output": 50.00, "cache_read": 1.00,  "cache_write": 12.50},
    "gpt-5.6-terra":     {"input": 2.00,   "output": 12.00, "cache_read": 0.20,  "cache_write": 2.50},
    "gpt-5.6-luna":      {"input": 0.20,   "output":  1.20, "cache_read": 0.02,  "cache_write": 0.25},
    "gpt-5.5":           {"input": 5.00,   "output": 30.00, "cache_read": 0.50,  "cache_write": 0.00},
    "gpt-5.4":           {"input": 2.50,   "output": 15.00, "cache_read": 0.25,  "cache_write": 0.00},
    "gpt-5.4-mini":      {"input": 0.75,   "output":  4.50, "cache_read": 0.075, "cache_write": 0.00},
    # xAI current API-equivalent estimates for Grok Build local usage.
    "grok-4.5":          {"input": 2.00,   "output":  6.00, "cache_read": 0.30, "cache_write": 0.00},
    "grok-build-0.1":    {"input": 1.00,   "output":  2.00, "cache_read": 0.20, "cache_write": 0.00},
}

PRICE_PREFIXES = sorted(PRICING, key=len, reverse=True)

# DeepSeek peak hours (UTC): 01:00–04:00 and 06:00–10:00 → 2× regular rates.
# Eastern (America/New_York) equivalents:
#   EST (UTC−5): 20:00–23:00 and 01:00–05:00
#   EDT (UTC−4): 21:00–00:00 and 02:00–06:00
DEEPSEEK_PEAK_UTC_HOURS = frozenset({1, 2, 3, 6, 7, 8, 9})
DEEPSEEK_PEAK_MULTIPLIER = 2.0


def is_deepseek_model(model):
    return bool(model) and "deepseek" in model.lower()


def parse_utc_hour(timestamp):
    """Extract UTC hour (0–23) from an ISO-8601 timestamp, or None."""
    if timestamp is None:
        return None
    if isinstance(timestamp, int):
        return timestamp if 0 <= timestamp <= 23 else None
    s = str(timestamp).strip()
    if not s:
        return None
    # Fast path: ISO strings store hour at positions 11–12 ("2026-07-22T21:39:20Z")
    if len(s) >= 13 and s[10] in ("T", " "):
        try:
            return int(s[11:13])
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).hour
    except Exception:
        return None


def deepseek_is_peak(timestamp=None, hour_utc=None):
    """True when the timestamp falls in DeepSeek peak hours (UTC).

    Peak windows (half-open): [01:00, 04:00) and [06:00, 10:00) UTC.
    Eastern: EST 8–11pm + 1–5am; EDT 9pm–midnight + 2–6am.
    """
    if hour_utc is None:
        hour_utc = parse_utc_hour(timestamp)
    if hour_utc is None:
        return False
    return hour_utc in DEEPSEEK_PEAK_UTC_HOURS


def get_pricing(model):
    if not model:
        return None
    if model in PRICING:
        return PRICING[model]
    for key in PRICE_PREFIXES:
        if model.startswith(key + "-"):
            return PRICING[key]
    # Substring fallback: match model family by keyword
    m = model.lower()
    if "fable" in m or "mythos" in m:
        return PRICING["claude-fable-5"]
    if "deepseek" in m:
        if "pro" in m:
            return PRICING["deepseek-v4-pro"]
        return PRICING["deepseek-v4-flash"]
    if "opus" in m:
        return PRICING["claude-opus-4-8"]
    if "sonnet" in m:
        return PRICING["claude-sonnet-4-6"]
    if "haiku" in m:
        return PRICING["claude-haiku-4-5"]
    if "gpt-6-astra" in m:
        return PRICING["gpt-6-astra"]
    if "gpt-5.6-sol" in m:
        return PRICING["gpt-5.6-sol"]
    if "gpt-5.6-terra" in m:
        return PRICING["gpt-5.6-terra"]
    if "gpt-5.6-luna" in m:
        return PRICING["gpt-5.6-luna"]
    if "gpt-5.6" in m:
        return PRICING["gpt-5.6-sol"]
    if "gpt-5.5" in m:
        return PRICING["gpt-5.5"]
    if "gpt-5.4-mini" in m:
        return PRICING["gpt-5.4-mini"]
    if "gpt-5.4" in m:
        return PRICING["gpt-5.4"]
    if "grok-build-0.1" in m:
        return PRICING["grok-build-0.1"]
    if "grok-4.5" in m or "grok-build-latest" in m:
        return PRICING["grok-4.5"]
    return None


def deepseek_request_price(model, timestamp):
    """Choose the V4 tariff at the recorded UTC time, including the 2026 price changes."""
    try:
        dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    stamp = dt.strftime("%Y-%m-%dT%H:%M")
    pro = "pro" in model.lower()
    if stamp < "2026-08-16T16:00":
        return (0.435, 0.87, 0.003625) if pro else (0.14, 0.28, 0.0028)
    rates = (0.66, 1.98, 0.022) if pro else (0.22, 0.66, 0.007)
    peak = dt.hour in DEEPSEEK_PEAK_UTC_HOURS
    if stamp >= "2026-09-10T04:00":
        if not pro:
            rates = (0.15, 0.60, 0.003)
        day = stamp[:10]
        holiday = "2026-09-25" <= day <= "2026-09-27" or "2026-10-01" <= day <= "2026-10-07"
        peak = peak and dt.weekday() < 5 and not holiday
    return tuple(rate * 2 for rate in rates) if peak else rates


def calc_cost(model, inp, out, cache_read, cache_creation, timestamp=None, hour_utc=None, cache_write_1h=0):
    p = get_pricing(model)
    if not p:
        return 0.0
    # Sol's temporary discount ran from Aug 21 through Nov 30 (UTC days).
    if p is PRICING["gpt-5.6-sol"] and timestamp and "2026-08-21" <= timestamp[:10] < "2026-12-01":
        p = {"input": 4, "output": 20, "cache_read": 0.4, "cache_write": 5}
    if timestamp and is_deepseek_model(model):
        rates = deepseek_request_price(model, timestamp)
        if rates:
            miss, output, hit = rates
            return ((inp + cache_creation) * miss + out * output + cache_read * hit) / 1_000_000
    cost = (
        inp            * p["input"]       / 1_000_000 +
        out            * p["output"]      / 1_000_000 +
        cache_read     * p["cache_read"]  / 1_000_000 +
        cache_creation * p["cache_write"] / 1_000_000
    )
    if cache_write_1h and model.lower().startswith("claude"):
        cost += cache_write_1h * (2 * p["input"] - p["cache_write"]) / 1_000_000
    if is_deepseek_model(model) and deepseek_is_peak(timestamp=timestamp, hour_utc=hour_utc):
        cost *= DEEPSEEK_PEAK_MULTIPLIER
    return cost


def turn_cost(model, inp, out, read, write, timestamp, hour_writes, reported_ticks):
    """Price one recorded request before combining requests into chart or CLI totals."""
    if reported_ticks is not None:
        return reported_ticks / 10_000_000_000
    inp, out, read, write = inp or 0, out or 0, read or 0, write or 0
    if get_pricing(model) is None:
        return None
    prompt = inp + read + write
    name = (model or "").lower()
    if name.startswith(("gpt-6", "gpt-5.6")) and prompt > 272_000:
        return calc_cost(model, 2 * inp, 1.5 * out, 2 * read, 2 * write, timestamp=timestamp)
    cost = calc_cost(model, inp, out, read, write, timestamp=timestamp, cache_write_1h=hour_writes)
    if name.startswith("claude-haiku-5-5") and prompt > 100_000:
        return 5 * cost
    if name.startswith("claude-sonnet-5-5") and timestamp and timestamp[:10] < "2026-10-07":
        cost += read * 0.10 / 1_000_000
    return cost


def _row_has(row, key):
    try:
        return key in row.keys()
    except Exception:
        return key in row


def aggregate_costs(hour_rows):
    """Roll up token sums + peak-aware costs from rows grouped by (model[, day], hour).

    Each row needs: model, inp/out/cr/cc/turns, and either hour or timestamp.
    Optional day field is preserved when present.
    Returns list of dicts keyed by model (and day if provided), with a 'cost' field.
    """
    buckets = {}
    for r in hour_rows:
        model = r["model"] if _row_has(r, "model") else "unknown"
        day = r["day"] if _row_has(r, "day") else None
        key = (day, model) if day is not None else model
        b = buckets.get(key)
        if b is None:
            b = {
                "model": model,
                "inp": 0, "out": 0, "cr": 0, "cc": 0, "turns": 0,
                "cost": 0.0, "has_cost": False,
            }
            if day is not None:
                b["day"] = day
            buckets[key] = b
        hour = r["hour"] if _row_has(r, "hour") else None
        if hour is None and _row_has(r, "timestamp"):
            hour = parse_utc_hour(r["timestamp"])
        inp = (r["inp"] if _row_has(r, "inp") else 0) or 0
        out = (r["out"] if _row_has(r, "out") else 0) or 0
        cr = (r["cr"] if _row_has(r, "cr") else 0) or 0
        cc = (r["cc"] if _row_has(r, "cc") else 0) or 0
        turns = (r["turns"] if _row_has(r, "turns") else 0) or 0
        b["inp"] += inp
        b["out"] += out
        b["cr"] += cr
        b["cc"] += cc
        b["turns"] += turns
        cost = r["cost"] if _row_has(r, "cost") else calc_cost(model, inp, out, cr, cc, hour_utc=hour)
        if cost is not None:
            b["cost"] += cost
            b["has_cost"] = True
    return list(buckets.values())

def fmt(n):
    if n >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)

def fmt_cost(c):
    return f"${c:.4f}"

def hr(char="-", width=60):
    print(char * width)

def require_db():
    if not DB_PATH.exists():
        print("Database not found. Run: python cli.py scan")
        sys.exit(1)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    # Ensure the schema is current before querying. The read commands query the
    # `agents` table and the `is_subagent`/`agent_id` columns, so a pre-existing
    # DB from before those were added would raise "no such column" when a read
    # command runs before the next scan migrates it. init_db is idempotent
    # (CREATE ... IF NOT EXISTS + additive column checks), so this is a cheap
    # no-op once migrated. Mirrors get_dashboard_data in dashboard.py.
    from scanner import init_db
    init_db(conn)
    conn.create_function("turn_cost", 8, turn_cost)
    return conn


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_scan(projects_dir=None):
    from scanner import scan
    scan(projects_dir=Path(projects_dir) if projects_dir else None,
         codex_dir=CODEX_DIR, grok_dir=GROK_DIR)


def cmd_today():
    conn = require_db()
    today = date.today().isoformat()

    # Group by hour so DeepSeek peak-valley (2×) rates apply correctly.
    hour_rows = conn.execute("""
        SELECT
            COALESCE(model, 'unknown')                as model,
            CAST(substr(timestamp, 12, 2) AS INTEGER) as hour,
            SUM(input_tokens)                         as inp,
            SUM(output_tokens)                        as out,
            SUM(cache_read_tokens)                    as cr,
            SUM(cache_creation_tokens)                as cc,
            SUM(turn_cost(model, input_tokens, output_tokens, cache_read_tokens,
                          cache_creation_tokens, timestamp, cache_write_1h, cost_usd_ticks)) AS cost,
            COUNT(*)                                  as turns
        FROM all_usage
        WHERE substr(timestamp, 1, 10) = ?
        GROUP BY model, hour
    """, (today,)).fetchall()
    rows = sorted(
        aggregate_costs(hour_rows),
        key=lambda r: -(r["inp"] + r["out"] + r["cr"] + r["cc"]),
    )

    sessions = conn.execute("""
        SELECT COUNT(DISTINCT session_id) as cnt
        FROM all_usage
        WHERE substr(timestamp, 1, 10) = ?
    """, (today,)).fetchone()

    subagent = conn.execute("""
        SELECT
            COUNT(*) as turns,
            SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) as tokens
        FROM all_usage
        WHERE substr(timestamp, 1, 10) = ?
          AND COALESCE(is_subagent, 0) = 1
    """, (today,)).fetchone()

    print()
    hr()
    print(f"  Today's Usage  ({today})")
    hr()

    if not rows:
        print("  No usage recorded today.")
        print()
        return

    total_inp = total_out = total_cr = total_cc = total_turns = 0
    total_cost = 0.0

    for r in rows:
        cost = r["cost"]
        total_cost += cost
        total_inp += r["inp"]
        total_out += r["out"]
        total_cr  += r["cr"]
        total_cc  += r["cc"]
        total_turns += r["turns"]
        cost_text = fmt_cost(cost) if r["has_cost"] else "n/a"
        print(f"  {r['model']:<30}  turns={r['turns']:<4}  in={fmt(r['inp']):<8}  out={fmt(r['out']):<8}  cost={cost_text}")

    hr()
    print(f"  {'TOTAL':<30}  turns={total_turns:<4}  in={fmt(total_inp):<8}  out={fmt(total_out):<8}  cost={fmt_cost(total_cost)} (known-price models)")
    print()
    print(f"  Sessions today:   {sessions['cnt']}")
    print(f"  Subagent tokens:  {fmt(subagent['tokens'] or 0)}  ({fmt(subagent['turns'] or 0)} turns)")
    print(f"  Cache read:       {fmt(total_cr)}")
    print(f"  Cache creation:   {fmt(total_cc)}")
    hr()
    print()
    conn.close()


def cmd_week():
    conn = require_db()

    today_d = date.today()
    start_d = today_d - timedelta(days=6)
    start = start_d.isoformat()
    end = today_d.isoformat()

    # Hour-bucketed so DeepSeek peak-valley rates apply correctly.
    hour_rows = conn.execute("""
        SELECT
            substr(timestamp, 1, 10)                   as day,
            COALESCE(model, 'unknown')                 as model,
            CAST(substr(timestamp, 12, 2) AS INTEGER)  as hour,
            SUM(input_tokens)                          as inp,
            SUM(output_tokens)                         as out,
            SUM(cache_read_tokens)                     as cr,
            SUM(cache_creation_tokens)                 as cc,
            SUM(turn_cost(model, input_tokens, output_tokens, cache_read_tokens,
                          cache_creation_tokens, timestamp, cache_write_1h, cost_usd_ticks)) AS cost,
            COUNT(*)                                   as turns
        FROM all_usage
        WHERE substr(timestamp, 1, 10) BETWEEN ? AND ?
        GROUP BY day, model, hour
    """, (start, end)).fetchall()
    by_day_model = aggregate_costs(hour_rows)
    # Re-aggregate by model only (sum day buckets)
    model_map = {}
    for r in by_day_model:
        m = r["model"]
        b = model_map.get(m)
        if b is None:
            b = {"model": m, "inp": 0, "out": 0, "cr": 0, "cc": 0, "turns": 0, "cost": 0.0}
            model_map[m] = b
        b["inp"] += r["inp"]; b["out"] += r["out"]
        b["cr"] += r["cr"]; b["cc"] += r["cc"]
        b["turns"] += r["turns"]; b["cost"] += r["cost"]
        b["has_cost"] = b.get("has_cost", False) or r["has_cost"]
    by_model = sorted(
        model_map.values(),
        key=lambda r: -(r["inp"] + r["out"] + r["cr"] + r["cc"]),
    )

    sessions = conn.execute("""
        SELECT COUNT(DISTINCT session_id) as cnt
        FROM all_usage
        WHERE substr(timestamp, 1, 10) BETWEEN ? AND ?
    """, (start, end)).fetchone()

    print()
    hr()
    print(f"  Weekly Usage  ({start} to {end})")
    hr()

    if not by_model:
        print("  No usage recorded in the last 7 days.")
        print()
        conn.close()
        return

    # Aggregate per-day across models (peak-aware costs already in by_day_model)
    per_day = {}
    for r in by_day_model:
        d = r["day"]
        bucket = per_day.setdefault(d, {"turns": 0, "inp": 0, "out": 0, "cost": 0.0})
        bucket["turns"] += r["turns"]
        bucket["inp"]   += r["inp"]
        bucket["out"]   += r["out"]
        bucket["cost"]  += r["cost"]

    print("  By Day:")
    for i in range(7):
        d = (start_d + timedelta(days=i)).isoformat()
        b = per_day.get(d, {"turns": 0, "inp": 0, "out": 0, "cost": 0.0})
        print(f"    {d}  turns={b['turns']:<4}  in={fmt(b['inp']):<8}  out={fmt(b['out']):<8}  cost={fmt_cost(b['cost'])}")

    hr()
    print("  By Model:")

    total_inp = total_out = total_cr = total_cc = total_turns = 0
    total_cost = 0.0
    for r in by_model:
        cost = r["cost"]
        total_cost  += cost
        total_inp   += r["inp"]
        total_out   += r["out"]
        total_cr    += r["cr"]
        total_cc    += r["cc"]
        total_turns += r["turns"]
        cost_text = fmt_cost(cost) if r["has_cost"] else "n/a"
        print(f"    {r['model']:<30}  turns={r['turns']:<4}  in={fmt(r['inp']):<8}  out={fmt(r['out']):<8}  cost={cost_text}")

    hr()
    print(f"    {'TOTAL':<30}  turns={total_turns:<4}  in={fmt(total_inp):<8}  out={fmt(total_out):<8}  cost={fmt_cost(total_cost)} (known-price models)")
    print()
    print(f"  Sessions this week:  {sessions['cnt']}")
    print(f"  Cache read:          {fmt(total_cr)}")
    print(f"  Cache creation:      {fmt(total_cc)}")
    hr()
    print()
    conn.close()


def cmd_stats():
    conn = require_db()

    # Session-level info (count, date range)
    session_info = conn.execute("""
        SELECT
            COUNT(*)                  as sessions,
            MIN(first_timestamp)      as first,
            MAX(last_timestamp)       as last
        FROM all_sessions
    """).fetchone()

    # All-time totals from turns (more accurate — per-turn model attribution)
    totals = conn.execute("""
        SELECT
            SUM(input_tokens)             as inp,
            SUM(output_tokens)            as out,
            SUM(cache_read_tokens)        as cr,
            SUM(cache_creation_tokens)    as cc,
            COUNT(*)                      as turns
        FROM all_usage
    """).fetchone()

    # By model+hour from turns (peak-aware DeepSeek costing needs the hour)
    hour_rows = conn.execute("""
        SELECT
            COALESCE(model, 'unknown')                as model,
            CAST(substr(timestamp, 12, 2) AS INTEGER) as hour,
            SUM(input_tokens)                         as inp,
            SUM(output_tokens)                        as out,
            SUM(cache_read_tokens)                    as cr,
            SUM(cache_creation_tokens)                as cc,
            SUM(turn_cost(model, input_tokens, output_tokens, cache_read_tokens,
                          cache_creation_tokens, timestamp, cache_write_1h, cost_usd_ticks)) AS cost,
            COUNT(*)                                  as turns
        FROM all_usage
        GROUP BY model, hour
    """).fetchall()
    by_model = sorted(
        aggregate_costs(hour_rows),
        key=lambda r: -(r["inp"] + r["out"] + r["cr"] + r["cc"]),
    )

    # Session counts per model (separate query — can't sum hour-split session counts)
    session_counts = {
        r["model"]: r["sessions"]
        for r in conn.execute("""
            SELECT COALESCE(model, 'unknown') as model,
                   COUNT(DISTINCT session_id) as sessions
            FROM all_usage
            GROUP BY model
        """).fetchall()
    }
    for r in by_model:
        r["sessions"] = session_counts.get(r["model"], 0)

    # Top 5 projects from turns (join with sessions for project name)
    top_projects = conn.execute("""
        SELECT
            COALESCE(s.project_name, 'unknown') as project_name,
            SUM(t.input_tokens)  as inp,
            SUM(t.output_tokens) as out,
            SUM(t.cache_read_tokens) as cr,
            SUM(t.cache_creation_tokens) as cc,
            COUNT(*)             as turns,
            COUNT(DISTINCT t.session_id) as sessions
        FROM all_usage t
        LEFT JOIN all_sessions s ON t.session_id = s.session_id
        GROUP BY s.project_name
        ORDER BY inp + out + cr + cc DESC
        LIMIT 5
    """).fetchall()

    # Subagent totals (subagent tokens are included in the all-time totals above)
    subagent = conn.execute("""
        SELECT
            COUNT(*) as turns,
            SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) as tokens
        FROM all_usage
        WHERE COALESCE(is_subagent, 0) = 1
    """).fetchone()

    # Daily average (last 30 days)
    daily_avg = conn.execute("""
        SELECT
            AVG(daily_inp) as avg_inp,
            AVG(daily_out) as avg_out
        FROM (
            SELECT
                substr(timestamp, 1, 10) as day,
                SUM(input_tokens) as daily_inp,
                SUM(output_tokens) as daily_out
            FROM all_usage
            WHERE timestamp >= datetime('now', '-30 days')
            GROUP BY day
        )
    """).fetchone()

    # Build total cost across all models (peak-aware)
    total_cost = sum(r["cost"] for r in by_model)

    print()
    hr("=")
    print("  AI Usage - All-Time Statistics")
    hr("=")

    first_date = (session_info["first"] or "")[:10]
    last_date = (session_info["last"] or "")[:10]
    print(f"  Period:           {first_date} to {last_date}")
    print(f"  Total sessions:   {session_info['sessions'] or 0:,}")
    print(f"  Total turns:      {fmt(totals['turns'] or 0)}")
    print(f"  Subagent turns:   {fmt(subagent['turns'] or 0)}")
    print()
    print(f"  Input tokens:     {fmt(totals['inp'] or 0):<12}  (non-cached prompt tokens)")
    print(f"  Output tokens:    {fmt(totals['out'] or 0):<12}  (generated tokens)")
    print(f"  Cache read:       {fmt(totals['cr'] or 0):<12}  (reused prompt tokens)")
    print(f"  Cache creation:   {fmt(totals['cc'] or 0):<12}  (prompt tokens written to cache)")
    print(f"  Subagent tokens:  {fmt(subagent['tokens'] or 0):<12}  (included in totals)")
    print()
    print(f"  Est. total cost:  ${total_cost:.4f}  (known-price models only)")
    hr()

    print("  By Model:")
    for r in by_model:
        cost = r["cost"]
        cost_text = fmt_cost(cost) if r["has_cost"] else "n/a"
        print(f"    {r['model']:<30}  sessions={r['sessions']:<4}  turns={fmt(r['turns']):<6}  "
              f"in={fmt(r['inp']):<8}  out={fmt(r['out']):<8}  cost={cost_text}")

    hr()
    print("  Top Projects:")
    for r in top_projects:
        print(f"    {(r['project_name'] or 'unknown'):<40}  sessions={r['sessions']:<3}  "
              f"turns={fmt(r['turns'] or 0):<6}  "
              f"tokens={fmt((r['inp'] or 0)+(r['out'] or 0)+(r['cr'] or 0)+(r['cc'] or 0))}")

    if daily_avg["avg_inp"]:
        hr()
        print("  Daily Average (last 30 days):")
        print(f"    Input:   {fmt(int(daily_avg['avg_inp'] or 0))}")
        print(f"    Output:  {fmt(int(daily_avg['avg_out'] or 0))}")

    hr("=")
    print()
    conn.close()


def cmd_accounts():
    """Print quotas and balances for the accounts switched on in CodexBar."""
    import codexbar_accounts

    payload = codexbar_accounts.refresh()
    print(codexbar_accounts.format_text(payload))
    print()


def cmd_dashboard(projects_dir=None, host=None, port=None, no_browser=False, surface=None):
    import threading
    import time

    from dashboard import serve

    host = host or os.environ.get("HOST", "localhost")
    port = int(port or os.environ.get("PORT", "8080"))

    # Bind and serve the port *first*, then scan in the background. A cold scan
    # over a large ~/.claude/projects backlog can take well over a minute, and
    # the VS Code extension kills the process if it doesn't answer /api/data
    # within ~10s (see vscode-extension/src/server-manager.ts). Serving up front
    # means the port is live immediately; the dashboard shows whatever's already
    # in the DB and auto-refreshes as the background scan commits new data.
    #
    # Capture cmd_scan into a local so the background thread closes over the
    # current binding — keeps the test suite's mock.patch(cli.cmd_scan) effective
    # and prevents the thread from ever touching the real DB after a patch lifts.
    scan = cmd_scan

    def background_scan():
        print("Scanning in the background...")
        scan(projects_dir=projects_dir)
        print("Background scan complete.")

    threading.Thread(target=background_scan, daemon=True).start()

    # Open a browser for users running this as a script (see README). The VS Code
    # extension passes --no-browser since it embeds the dashboard in a webview.
    if not no_browser:
        import webbrowser

        def open_browser():
            time.sleep(1.0)
            webbrowser.open(f"http://{host}:{port}")

        threading.Thread(target=open_browser, daemon=True).start()

    serve(host=host, port=port, surface=surface)


# ── Entry point ───────────────────────────────────────────────────────────────

USAGE = """
Claude Code Usage Dashboard

Usage:
  python cli.py scan [--projects-dir PATH]   Scan JSONL files and update database
  python cli.py today                        Show today's usage summary
  python cli.py week                         Show last 7 days (per-day + by-model)
  python cli.py stats                        Show all-time statistics
  python cli.py dashboard [--projects-dir PATH] [--host HOST] [--port PORT] [--no-browser] [--surface SURFACE]
                                                 Scan + start dashboard (opens a browser unless --no-browser)
  python cli.py accounts                     Show the accounts switched on in CodexBar
  python cli.py --version                    Print the version and exit
"""

COMMANDS = {
    "scan": cmd_scan,
    "today": cmd_today,
    "week": cmd_week,
    "stats": cmd_stats,
    "dashboard": cmd_dashboard,
    "accounts": cmd_accounts,
}

def parse_named_arg(args, flag):
    """Extract a --flag VALUE pair from an argument list."""
    for i, arg in enumerate(args):
        if arg == flag and i + 1 < len(args):
            return args[i + 1]
    return None

def main():
    """Console entry point (``claude-usage``) and ``python cli.py`` dispatch."""
    if len(sys.argv) >= 2 and sys.argv[1] in ("--version", "-V", "version"):
        print(VERSION)
        sys.exit(0)

    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(USAGE)
        sys.exit(0)

    command = sys.argv[1]
    rest = sys.argv[2:]
    projects_dir = parse_named_arg(rest, "--projects-dir")

    if command == "dashboard":
        cmd_dashboard(
            projects_dir=projects_dir,
            host=parse_named_arg(rest, "--host"),
            port=parse_named_arg(rest, "--port"),
            no_browser="--no-browser" in rest,
            surface=parse_named_arg(rest, "--surface"),
        )
    elif command == "scan" and projects_dir:
        cmd_scan(projects_dir=projects_dir)
    else:
        COMMANDS[command]()


if __name__ == "__main__":
    main()

"""Private single-user archive. Each provider snapshot replaces whole days."""
import json
import sqlite3
from datetime import date
from pathlib import Path

HISTORY = Path.home() / ".claude" / "usage-account-history.sqlite3"


def combine(payload, path=HISTORY, *, remember=True):
    """Append only days absent from the fresh feed. Never archive account metadata."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS history (provider TEXT, day TEXT, "
                       "records TEXT NOT NULL, PRIMARY KEY(provider,day))")
            for item in payload.get("providers", []):
                provider = item.get("provider")
                if provider not in ("deepseek", "openrouter"):
                    continue
                rows = item.setdefault("chart_rows", [])
                days = {}
                for row in rows:
                    day = date.fromisoformat(row["day"]).isoformat()
                    days.setdefault(day, []).append(row)
                if remember and not item.get("error"):
                    db.executemany("INSERT OR REPLACE INTO history VALUES (?,?,?)",
                                   [(provider, day, json.dumps(batch, allow_nan=False))
                                    for day, batch in days.items()])
                extra = 0
                for day, records in db.execute("SELECT day,records FROM history WHERE provider=? ORDER BY day", (provider,)):
                    if day not in days:
                        rows.extend(json.loads(records))
                        extra += 1
                if extra:
                    item["note"] = ((item.get("note") or "") +
                                    f" Includes {extra} additional archived days in the charts.").strip()
                    rows.sort(key=lambda row: (row["day"], row["model"]))
    finally:
        db.close()
    return payload

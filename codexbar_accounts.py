"""Read the accounts turned on in CodexBar.

CodexBar (the menu-bar app) already signs in to each provider, including
website cookies. This module asks the CodexBar command-line tool for those
accounts and keeps a small summary for the dashboard. OpenRouter's activity
request reads the configured management key in memory. No key is written to the account cache.
"""

import json
import os
import re
import shutil
import subprocess
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "codexbar" / "config.json"
CACHE_PATH = Path.home() / ".claude" / "codexbar-accounts-cache.json"
CACHE_TTL_SECONDS = 180

# The local dashboard already prices DeepSeek calls that Claude Code wrote
# into its own logs. CodexBar's DeepSeek account is the website total for the
# same login. Those local calls are a subset of the website total, so the
# dashboard must not add the two dollar amounts together.
DEEPSEEK_OVERLAP_NOTE = (
    "The daily and model charts use this website total for the days it covers. "
    "Claude Code's DeepSeek log is left out on those days so the same usage is not counted twice. "
    "Older days still come from the Claude Code log. The website total is not split by project."
)

DISPLAY_NAMES = {
    "codex": "Codex",
    "claude": "Claude",
    "openrouter": "OpenRouter",
    "mistral": "Mistral",
    "deepseek": "DeepSeek",
    "grok": "Grok",
}

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def display_name(provider_id):
    if not provider_id:
        return "Account"
    return DISPLAY_NAMES.get(provider_id, provider_id.replace("-", " ").title())


def find_codexbar():
    """Locate the CodexBar command. The app in /Applications is the real source."""
    override = os.environ.get("CODEXBAR_BIN")
    candidates = []
    if override:
        candidates.append(override)
    found = shutil.which("codexbar")
    if found:
        candidates.append(found)
    candidates.extend([
        "/opt/homebrew/bin/codexbar",
        "/usr/local/bin/codexbar",
        "/Applications/CodexBar.app/Contents/Helpers/CodexBarCLI",
        "/System/Applications/CodexBar.app/Contents/Helpers/CodexBarCLI",
    ])
    seen = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        path = Path(candidate)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def enabled_provider_ids(config=None, config_path=None):
    """Provider ids switched on in CodexBar. Token values are never returned."""
    if config is None:
        config = _read_config(config_path)
    ids = []
    for provider in config.get("providers") or []:
        if not isinstance(provider, dict):
            continue
        if provider.get("enabled") and provider.get("id"):
            ids.append(str(provider["id"]))
    return ids


def _loads_json(text):
    text = (text or "").strip()
    if not text:
        raise json.JSONDecodeError("empty", text, 0)
    start_list = text.find("[")
    start_obj = text.find("{")
    starts = [i for i in (start_list, start_obj) if i >= 0]
    if not starts:
        raise json.JSONDecodeError("no json", text, 0)
    return json.loads(text[min(starts):])


def _window(window_id, label, raw):
    if not isinstance(raw, dict):
        return None
    if raw.get("usedPercent") is None and not raw.get("resetDescription") and not raw.get("resetsAt"):
        return None
    return {
        "id": window_id,
        "label": label or window_id.title(),
        "used_percent": raw.get("usedPercent"),
        "resets_at": raw.get("resetsAt"),
        "reset_description": raw.get("resetDescription"),
        "window_minutes": raw.get("windowMinutes"),
    }


def _detail_blocks(usage):
    blocks = []
    for block in usage.get("details") or []:
        if not isinstance(block, dict):
            continue
        rows = []
        for row in (block.get("rows") or [])[:8]:
            if not isinstance(row, dict):
                continue
            label = row.get("label")
            value = row.get("value")
            if label is None and value is None:
                continue
            rows.append({
                "label": label,
                "value": value,
                "secondary": row.get("secondaryValue"),
            })
        chart = None
        raw_chart = block.get("chart") if isinstance(block.get("chart"), dict) else None
        points = (raw_chart or {}).get("points") or []
        trimmed = []
        for point in points[-10:]:
            if isinstance(point, dict) and point.get("label") is not None:
                trimmed.append({"label": point.get("label"), "value": point.get("value")})
        if trimmed and raw_chart:
            chart = {
                "title": raw_chart.get("title"),
                "unit": raw_chart.get("unit"),
                "points": trimmed,
            }
        if rows or chart:
            blocks.append({"title": block.get("title"), "rows": rows, "chart": chart})
    return blocks[:4]


def _mistral_block(usage):
    mistral = usage.get("mistralUsage")
    if not isinstance(mistral, dict):
        return None
    points = []
    for day in (mistral.get("daily") or [])[-10:]:
        if isinstance(day, dict) and day.get("day") is not None:
            points.append({"label": day.get("day"), "value": day.get("cost")})
    total = mistral.get("totalCost")
    rows = []
    if isinstance(total, (int, float)):
        rows.append({"label": "API spend in this export", "value": f"${total:.2f}", "secondary": None})
    if not rows and not points:
        return None
    return {
        "title": "Recent API spend",
        "rows": rows,
        "chart": {"title": "Daily cost", "unit": "USD", "points": points} if points else None,
    }


def _num(value):
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        return value
    return 0


def _money(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str):
        return None
    cleaned = value.replace("$", "").replace(",", "").split("·")[0].strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _chart_row(day, model, provider, input_tokens=0, output_tokens=0, cache_read=0, cost=0, turns=0):
    return {
        "day": day,
        "model": model,
        "provider": provider,
        "input": int(input_tokens or 0),
        "output": int(output_tokens or 0),
        "cache_read": int(cache_read or 0),
        "cache_creation": 0,
        "turns": int(turns or 0),
        "cost": float(cost or 0),
    }


def mistral_chart_rows(usage):
    """Per-day, per-model token rows from Mistral's website export."""
    mistral = usage.get("mistralUsage") if isinstance(usage, dict) else None
    if not isinstance(mistral, dict):
        return []
    rows = []
    for day in mistral.get("daily") or []:
        if not isinstance(day, dict) or not day.get("day"):
            continue
        models = [m for m in (day.get("models") or []) if isinstance(m, dict) and m.get("name")]
        if models:
            for model in models:
                rows.append(_chart_row(
                    day["day"], model["name"], "mistral",
                    model.get("inputTokens"), model.get("outputTokens"),
                    model.get("cachedTokens"), model.get("cost"),
                ))
        else:
            rows.append(_chart_row(
                day["day"], "mistral (account)", "mistral",
                day.get("inputTokens"), day.get("outputTokens"),
                day.get("cachedTokens"), day.get("cost"),
            ))
    return rows


def deepseek_chart_parts(usage):
    """Daily token totals, plus each model's website spend."""
    if not isinstance(usage, dict):
        return [], []
    token_points = {}
    cost_points = {}
    model_costs = []
    for block in usage.get("details") or []:
        if not isinstance(block, dict):
            continue
        chart = block.get("chart") if isinstance(block.get("chart"), dict) else {}
        title = (chart.get("title") or "").lower()
        unit = chart.get("unit")
        if "token" in title or unit == "tokens":
            for point in chart.get("points") or []:
                if isinstance(point, dict) and point.get("label") is not None:
                    token_points[str(point["label"])] = _num(point.get("value"))
        elif "cost" in title or unit == "USD":
            for point in chart.get("points") or []:
                if isinstance(point, dict) and point.get("label") is not None:
                    cost_points[str(point["label"])] = _num(point.get("value"))
        if block.get("title") == "Spend":
            for row in block.get("rows") or []:
                if not isinstance(row, dict) or not row.get("label"):
                    continue
                amount = _money(row.get("value"))
                if not amount:
                    continue
                model_costs.append({
                    "model": row["label"],
                    "cost": amount,
                    "provider": "deepseek",
                })
    rows = []
    for day in sorted(token_points.keys() | cost_points.keys()):
        row = _chart_row(day, "deepseek (account)", "deepseek", cost=cost_points.get(day, 0))
        row["unclassified"] = int(token_points.get(day, 0))
        rows.append(row)
    return rows, model_costs


def parse_openrouter_activity(payloads, latest_completed):
    """Collapse OpenRouter activity rows into one chart row per day and model."""
    latest = latest_completed
    cutoff_date = datetime.fromisoformat(latest).date() - timedelta(days=29)
    cutoff = cutoff_date.isoformat()
    seen = set()
    grouped = {}
    for payload in payloads:
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            continue
        for row in data:
            if not isinstance(row, dict):
                continue
            raw_date = str(row.get("date") or "")[:10]
            if len(raw_date) != 10 or raw_date > latest or raw_date < cutoff:
                continue
            model = row.get("model_permaslug") or row.get("model") or "openrouter (account)"
            model = str(model).strip() or "openrouter (account)"
            identity = (raw_date, model, row.get("endpoint_id"), row.get("provider_name"))
            if identity in seen:
                continue
            seen.add(identity)
            bucket = grouped.setdefault((raw_date, model), {
                "input": 0, "output": 0, "cost": 0.0, "turns": 0,
            })
            bucket["input"] += int(_num(row.get("prompt_tokens")))
            bucket["output"] += int(_num(row.get("completion_tokens")))
            bucket["turns"] += int(_num(row.get("requests")))
            bucket["cost"] += _num(row.get("usage")) + _num(row.get("byok_usage_inference"))
    rows = []
    for (day, model), bucket in sorted(grouped.items()):
        rows.append(_chart_row(
            day, model, "openrouter",
            bucket["input"], bucket["output"], 0, bucket["cost"], bucket["turns"],
        ))
    return rows


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_openrouter_activity(token, opener=None):
    """Ask OpenRouter for the same activity export CodexBar uses. The key stays in memory."""
    if not token:
        return []
    latest = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    urls = [
        "https://openrouter.ai/api/v1/activity",
        "https://openrouter.ai/api/v1/activity?date=" + latest,
    ]
    payloads = []
    open_url = opener or urllib.request.build_opener(_NoRedirect()).open
    for url in urls:
        request = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + token,
            "X-Title": "claude-usage",
        })
        try:
            with open_url(request, timeout=20) as response:
                payloads.append(json.loads(response.read().decode("utf-8")))
        except (OSError, json.JSONDecodeError, ValueError):
            return []
    return parse_openrouter_activity(payloads, latest)


def _openrouter_token(config):
    for provider in (config or {}).get("providers") or []:
        if not isinstance(provider, dict) or provider.get("id") != "openrouter":
            continue
        # CodexBar keeps the activity credential separate from spending keys.
        management = (provider.get("pluginSecrets") or {}).get("OPENROUTER_MANAGEMENT_API_KEY")
        if isinstance(management, str) and management.strip():
            return management.strip()
        if provider.get("apiKey"):
            return provider["apiKey"]
        accounts = ((provider.get("tokenAccounts") or {}).get("accounts")) or []
        index = (provider.get("tokenAccounts") or {}).get("activeIndex") or 0
        chosen = None
        if isinstance(index, int) and 0 <= index < len(accounts):
            chosen = accounts[index]
        elif accounts:
            chosen = accounts[0]
        if isinstance(chosen, dict):
            return chosen.get("token") or None
    return None


def _read_config(config_path=None):
    path = Path(config_path) if config_path else CONFIG_PATH
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _clean_org(value):
    if not value or not isinstance(value, str):
        return None
    if _UUID_RE.match(value.strip()):
        return None
    return value


def normalize_provider(raw):
    """Turn one CodexBar provider payload into the fields the dashboard shows."""
    if not isinstance(raw, dict):
        return {
            "provider": None,
            "name": "Account",
            "error": "CodexBar returned something that was not an account.",
        }
    provider = raw.get("provider")
    error = raw.get("error")
    base = {
        "provider": provider,
        "name": display_name(provider),
        "source": raw.get("source"),
        "account": raw.get("account"),
        "plan": None,
        "organization": None,
        "updated_at": None,
        "subscription_renews_at": None,
        "reset_credits": None,
        "windows": [],
        "pace": [],
        "details": [],
        "chart_rows": [],
        "model_costs": [],
        "note": DEEPSEEK_OVERLAP_NOTE if provider == "deepseek" else None,
        "error": None,
    }
    if isinstance(error, dict) and error.get("message"):
        base["error"] = error.get("message")
        return base
    if isinstance(error, str) and error:
        base["error"] = error
        return base

    usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
    identity = usage.get("identity") if isinstance(usage.get("identity"), dict) else {}
    dashboard = raw.get("openaiDashboard") if isinstance(raw.get("openaiDashboard"), dict) else {}

    account = (
        usage.get("accountEmail")
        or identity.get("accountEmail")
        or raw.get("account")
        or dashboard.get("signedInEmail")
    )
    plan = usage.get("loginMethod") or identity.get("loginMethod")
    if provider == "codex" and dashboard.get("accountPlan"):
        plan = dashboard.get("accountPlan")
    elif dashboard.get("accountPlan") and not plan:
        plan = dashboard.get("accountPlan")

    labels = raw.get("rateWindowLabels") if isinstance(raw.get("rateWindowLabels"), dict) else {}
    windows = []
    for key in ("primary", "secondary", "tertiary"):
        window = _window(key, labels.get(key), usage.get(key))
        if window:
            windows.append(window)
    for extra in usage.get("extraRateWindows") or []:
        if not isinstance(extra, dict):
            continue
        window = _window(extra.get("id") or "extra", extra.get("title"), extra.get("window"))
        if window:
            windows.append(window)

    pace = []
    raw_pace = raw.get("pace") if isinstance(raw.get("pace"), dict) else {}
    for key, item in raw_pace.items():
        if isinstance(item, dict) and item.get("summary"):
            pace.append({"id": key, "summary": item.get("summary")})

    details = _detail_blocks(usage)
    mistral_block = _mistral_block(usage)
    if mistral_block:
        details.append(mistral_block)
    chart_rows = mistral_chart_rows(usage) if provider == "mistral" else []
    model_costs = []
    if provider == "deepseek":
        chart_rows, model_costs = deepseek_chart_parts(usage)

    credits = raw.get("resetCredits") if isinstance(raw.get("resetCredits"), dict) else {}
    available = credits.get("available")
    codex_credits = usage.get("codexResetCredits") if isinstance(usage.get("codexResetCredits"), dict) else {}
    if available is None:
        available = codex_credits.get("availableCount")

    base.update({
        "account": account,
        "plan": plan,
        "organization": _clean_org(usage.get("accountOrganization") or identity.get("accountOrganization")),
        "updated_at": usage.get("updatedAt"),
        "subscription_renews_at": dashboard.get("subscriptionRenewsAt"),
        "reset_credits": available,
        "windows": windows,
        "pace": pace,
        "details": details[:5],
        "chart_rows": chart_rows,
        "model_costs": model_costs,
    })
    return base


def fetch_provider(binary, provider_id, timeout=45):
    try:
        completed = subprocess.run(
            [binary, "usage", "--provider", provider_id, "--format", "json"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"provider": provider_id, "error": {"message": "CodexBar took too long to answer."}}
    except OSError as exc:
        return {"provider": provider_id, "error": {"message": f"Could not run CodexBar ({exc})."}}
    try:
        payload = _loads_json(completed.stdout)
    except json.JSONDecodeError:
        message = "CodexBar did not return account data."
        if completed.returncode:
            message = f"CodexBar could not read {display_name(provider_id)}."
        return {"provider": provider_id, "error": {"message": message}}
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and item.get("provider") == provider_id:
                return item
        return payload[0] if payload else {"provider": provider_id, "error": {"message": "CodexBar returned no account."}}
    if isinstance(payload, dict):
        payload.setdefault("provider", provider_id)
        return payload
    return {"provider": provider_id, "error": {"message": "CodexBar returned no account."}}


def empty_cache(error=None):
    return {
        "fetched_at": None,
        "error": error,
        "providers": [],
    }


def read_cache(cache_path=None):
    path = Path(cache_path) if cache_path else CACHE_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty_cache()
    if not isinstance(data, dict):
        return empty_cache()
    data.setdefault("providers", [])
    for provider in data["providers"]:
        if isinstance(provider, dict) and provider.get("provider") == "deepseek":
            for row in provider.get("chart_rows", []):
                if isinstance(row, dict) and "unclassified" not in row:
                    row["unclassified"] = row.get("input", 0)
                    row["input"] = 0
    data.setdefault("error", None)
    data.setdefault("fetched_at", None)
    return data


def is_stale(cache, ttl_seconds=CACHE_TTL_SECONDS):
    fetched = (cache or {}).get("fetched_at")
    if not fetched:
        return True
    try:
        stamp = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
    except ValueError:
        return True
    age = (datetime.now(timezone.utc) - stamp).total_seconds()
    return age >= ttl_seconds


def write_cache(payload, cache_path=None):
    path = Path(cache_path) if cache_path else CACHE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.touch(mode=0o600, exist_ok=True)
    temporary.chmod(0o600)
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    temporary.replace(path)


def refresh(config_path=None, cache_path=None, binary=None, timeout=45, lookup=True):
    """Ask CodexBar for every switched-on account and save the summary."""
    if binary is None and lookup:
        binary = find_codexbar()
    config = _read_config(config_path)
    provider_ids = enabled_provider_ids(config=config)
    if binary is None:
        payload = {
            "fetched_at": now_iso(),
            "error": "CodexBar was not found. The app should be in Applications, or the codexbar command should be on your PATH.",
            "providers": [],
        }
        write_cache(payload, cache_path=cache_path)
        return payload
    if not provider_ids:
        payload = {
            "fetched_at": now_iso(),
            "error": "No accounts are switched on in CodexBar.",
            "providers": [],
        }
        write_cache(payload, cache_path=cache_path)
        return payload

    providers = []
    openrouter_token = _openrouter_token(config)
    for provider_id in provider_ids:
        raw = fetch_provider(binary, provider_id, timeout=timeout)
        item = normalize_provider(raw)
        if provider_id == "openrouter":
            rows = fetch_openrouter_activity(openrouter_token)
            item["chart_rows"] = rows
            if rows:
                tokens = sum(r["input"] + r["output"] for r in rows)
                spend = sum(r["cost"] for r in rows)
                item["note"] = (f"Included in daily and model totals for the last 30 completed UTC days"
                                f" • {tokens:,} tokens • ${spend:,.2f} including BYOK inference.")
            else:
                item["note"] = ("No daily OpenRouter activity imported. If you have usage, "
                                "check the management key in CodexBar.")
        providers.append(item)
    payload = {"fetched_at": now_iso(), "error": None, "providers": providers}
    if cache_path is None and config_path is None:
        import account_history
        from copy import deepcopy
        account_history.combine(deepcopy(payload))
    write_cache(payload, cache_path=cache_path)
    return payload


def format_text(payload):
    """Plain-text summary for the terminal. No secrets."""
    lines = []
    if payload.get("error") and not payload.get("providers"):
        lines.append(payload["error"])
        return "\n".join(lines)
    fetched = payload.get("fetched_at") or "unknown time"
    lines.append(f"Accounts from CodexBar ({fetched})")
    for provider in payload.get("providers") or []:
        lines.append("")
        title = provider.get("name") or "Account"
        account = provider.get("account") or "no email on file"
        plan = provider.get("plan")
        header = f"{title} — {account}"
        if plan:
            header += f" — {plan}"
        lines.append(header)
        source = provider.get("source")
        if source:
            lines.append(f"  source: {source}")
        if provider.get("error"):
            lines.append(f"  {provider['error']}")
            continue
        if provider.get("organization"):
            lines.append(f"  {provider['organization']}")
        renews = provider.get("subscription_renews_at")
        if renews:
            lines.append(f"  subscription renews: {renews}")
        credits = provider.get("reset_credits")
        if credits:
            lines.append(f"  reset credits: {credits}")
        for window in provider.get("windows") or []:
            percent = window.get("used_percent")
            percent_text = f"{round(percent)}% used" if isinstance(percent, (int, float)) else "usage"
            extra = window.get("reset_description") or window.get("resets_at") or ""
            suffix = f" — {extra}" if extra else ""
            lines.append(f"  {window.get('label')}: {percent_text}{suffix}")
        for item in provider.get("pace") or []:
            lines.append(f"  {item.get('summary')}")
        for block in provider.get("details") or []:
            title = block.get("title")
            if title:
                lines.append(f"  {title}")
            for row in block.get("rows") or []:
                secondary = f" ({row['secondary']})" if row.get("secondary") else ""
                lines.append(f"    {row.get('label')}: {row.get('value')}{secondary}")
        if provider.get("note"):
            lines.append(f"  note: {provider['note']}")
    return "\n".join(lines)

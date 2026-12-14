"""CodexBar account summaries. Fixtures only — no live logins or API keys."""

import json
import tempfile
import unittest
from pathlib import Path

import codexbar_accounts as accounts


def _provider(**overrides):
    raw = {
        "provider": "claude",
        "source": "web",
        "usage": {
            "accountEmail": "person@example.com",
            "loginMethod": "Max",
            "updatedAt": "2026-10-15T00:00:00Z",
            "primary": {
                "usedPercent": 29,
                "resetsAt": "2026-10-15T07:00:00Z",
                "resetDescription": "Oct 15 at 3:00AM",
                "windowMinutes": 300,
            },
            "secondary": {
                "usedPercent": 38,
                "resetDescription": "Oct 17 at 2:00PM",
                "windowMinutes": 10080,
            },
            "details": [{
                "title": "Credits",
                "rows": [{"label": "Limit Reset Credits", "value": "1 available", "secondaryValue": "Expires soon"}],
            }],
        },
        "rateWindowLabels": {"primary": "Session", "secondary": "Weekly"},
        "pace": {"primary": {"summary": "On pace"}},
    }
    raw.update(overrides)
    return raw


class NormalizeTests(unittest.TestCase):
    def test_keeps_windows_pace_and_details(self):
        item = accounts.normalize_provider(_provider())
        self.assertEqual(item["name"], "Claude")
        self.assertEqual(item["account"], "person@example.com")
        self.assertEqual(item["plan"], "Max")
        self.assertEqual(item["windows"][0]["label"], "Session")
        self.assertEqual(item["windows"][0]["used_percent"], 29)
        self.assertEqual(item["pace"][0]["summary"], "On pace")
        self.assertEqual(item["details"][0]["rows"][0]["value"], "1 available")
        self.assertIsNone(item["error"])

    def test_codex_plan_comes_from_the_dashboard_block(self):
        item = accounts.normalize_provider({
            "provider": "codex",
            "source": "oauth",
            "openaiDashboard": {
                "accountPlan": "Plus",
                "signedInEmail": "codex@example.com",
                "subscriptionRenewsAt": "2026-11-13T00:00:00Z",
            },
            "usage": {"loginMethod": "plus", "accountEmail": "codex@example.com"},
        })
        self.assertEqual(item["plan"], "Plus")
        self.assertEqual(item["subscription_renews_at"], "2026-11-13T00:00:00Z")

    def test_deepseek_note_marks_the_website_total_as_already_including_local_logs(self):
        item = accounts.normalize_provider({
            "provider": "deepseek",
            "source": "web",
            "usage": {
                "primary": {"usedPercent": 0, "resetDescription": "$11.09 left"},
                "details": [{
                    "title": "Usage",
                    "rows": [{"label": "Today", "value": "$0.73"}],
                    "chart": {"title": "Daily tokens", "unit": "tokens", "points": [
                        {"label": "2026-10-01", "value": 10},
                        {"label": "2026-10-02", "value": 12},
                    ]},
                }],
            },
        })
        self.assertIn("website total", item["note"])
        self.assertIn("not counted twice", item["note"])
        self.assertEqual(item["details"][0]["chart"]["points"][1]["value"], 12)

    def test_drops_uuid_organization_and_ignores_secret_fields(self):
        item = accounts.normalize_provider({
            "provider": "grok",
            "source": "grok-cli-proxy",
            "token": "secret-value",
            "usage": {
                "accountEmail": "grok@example.com",
                "loginMethod": "SuperGrok",
                "accountOrganization": "97d4f2b2-6c3b-4b87-838b-047113f5bf01",
                "primary": {"usedPercent": 73, "windowMinutes": 10080},
            },
            "rateWindowLabels": {"primary": "Weekly"},
        })
        self.assertIsNone(item["organization"])
        self.assertNotIn("secret-value", json.dumps(item))
        self.assertEqual(item["windows"][0]["label"], "Weekly")

    def test_mistral_spend_is_summarized_without_per_model_token_dumps(self):
        item = accounts.normalize_provider({
            "provider": "mistral",
            "source": "web",
            "usage": {
                "loginMethod": "API spend: $40 this month",
                "extraRateWindows": [{
                    "title": "Monthly Plan",
                    "id": "mistral-monthly-plan",
                    "window": {"usedPercent": 11.5, "resetDescription": "$34 / $300"},
                }],
                "mistralUsage": {
                    "totalCost": 40.33,
                    "daily": [
                        {"day": "2026-10-13", "cost": 3.47, "inputTokens": 999, "models": [{"name": "secret-model"}]},
                        {"day": "2026-10-14", "cost": 2.36, "inputTokens": 999},
                    ],
                },
            },
        })
        self.assertEqual(item["windows"][0]["label"], "Monthly Plan")
        blob = json.dumps(item)
        self.assertNotIn("inputTokens", blob)
        self.assertIn("40.33", blob)
        self.assertEqual(item["chart_rows"][0]["model"], "secret-model")
        self.assertEqual(item["chart_rows"][0]["input"], 0)
        self.assertEqual(item["chart_rows"][1]["model"], "mistral (account)")
        self.assertEqual(item["chart_rows"][1]["input"], 999)

    def test_deepseek_daily_total_and_model_spend(self):
        item = accounts.normalize_provider({
            "provider": "deepseek",
            "source": "web",
            "usage": {"details": [
                {"title": "Usage", "chart": {"title": "Daily tokens", "unit": "tokens", "points": [
                    {"label": "2026-10-13", "value": 1000},
                    {"label": "2026-10-14", "value": 50},
                ]}},
                {"title": "Spend", "rows": [
                    {"label": "deepseek-flash", "value": "$2.50"},
                    {"label": "deepseek-v4-pro", "value": "$0.0000"},
                ], "chart": {"title": "Daily cost", "unit": "USD", "points": [
                    {"label": "2026-10-13", "value": 2.5},
                ]}},
            ]},
        })
        self.assertEqual(item["chart_rows"][0]["model"], "deepseek (account)")
        self.assertEqual(item["chart_rows"][0]["input"], 0)
        self.assertEqual(item["chart_rows"][0]["unclassified"], 1000)
        self.assertEqual(item["chart_rows"][0]["cost"], 2.5)
        self.assertEqual(item["model_costs"], [{"model": "deepseek-flash", "cost": 2.5, "provider": "deepseek"}])

    def test_openrouter_activity_groups_days_without_keeping_the_key(self):
        rows = accounts.parse_openrouter_activity([
            {"data": [
                {"date": "2026-10-13", "model": "openai/gpt-5.6", "endpoint_id": "a",
                 "prompt_tokens": 10, "completion_tokens": 4, "requests": 2, "usage": 0.5},
                {"date": "2026-10-13", "model": "openai/gpt-5.6", "endpoint_id": "a",
                 "prompt_tokens": 10, "completion_tokens": 4, "requests": 2, "usage": 0.5},
                {"date": "2026-10-13", "model": "x-ai/grok-4", "endpoint_id": "b",
                 "prompt_tokens": 3, "completion_tokens": 1, "requests": 1, "usage": 0.2},
            ]},
            {"data": []},
        ], "2026-10-14")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["input"], 10)
        self.assertEqual(rows[1]["model"], "x-ai/grok-4")
        self.assertNotIn("sk-or", json.dumps(rows))

    def test_error_payload_stays_short(self):
        item = accounts.normalize_provider({
            "provider": "openrouter",
            "source": "api",
            "error": {"message": "API key was rejected."},
        })
        self.assertEqual(item["error"], "API key was rejected.")
        self.assertEqual(item["windows"], [])


class ConfigTests(unittest.TestCase):
    def test_enabled_ids_skip_tokens(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({
                "providers": [
                    {"id": "codex", "enabled": True},
                    {"id": "openai", "enabled": False},
                    {
                        "id": "openrouter",
                        "enabled": True,
                        "tokenAccounts": {"accounts": [{"token": "sk-or-v1-secret", "label": "codex bar"}]},
                    },
                ]
            }), encoding="utf-8")
            ids = accounts.enabled_provider_ids(config_path=path)
        self.assertEqual(ids, ["codex", "openrouter"])
        self.assertNotIn("sk-or-v1-secret", json.dumps(ids))


class FetchTests(unittest.TestCase):
    def test_management_activity_even_when_balance_fails(self):
        from unittest.mock import patch
        config = {"providers": [{"id": "openrouter", "enabled": True,
            "pluginSecrets": {"OPENROUTER_MANAGEMENT_API_KEY": "management-fixture"},
            "apiKey": "other", "tokenAccounts": {"accounts": [{"token": "spending"}]}}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(config))
            cache = Path(tmp) / "cache.json"
            rows = [accounts._chart_row("2026-12-01", "model", "openrouter", 5, 7, cost=2)]
            with patch.object(accounts, "fetch_provider", return_value={"provider":"openrouter", "error":"balance unavailable"}), patch.object(accounts, "fetch_openrouter_activity", return_value=rows) as fetch:
                result = accounts.refresh(config_path=path, cache_path=cache, binary="fixture")
            fetch.assert_called_once_with("management-fixture")
            self.assertEqual(result["providers"][0]["chart_rows"], rows)
            self.assertNotIn("management-fixture", cache.read_text())


    def test_missing_binary_is_a_clear_cache_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache.json"
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"providers": [{"id": "claude", "enabled": True}]}), encoding="utf-8")
            payload = accounts.refresh(config_path=config, cache_path=cache, lookup=False)
            self.assertIn("CodexBar was not found", payload["error"])
            self.assertEqual(payload["providers"], [])
            self.assertEqual(accounts.read_cache(cache)["error"], payload["error"])
            self.assertTrue(accounts.is_stale({"fetched_at": None}))
            self.assertFalse(accounts.is_stale({"fetched_at": accounts.now_iso()}, ttl_seconds=3600))

    def test_format_text_includes_the_account_and_not_a_token(self):
        text = accounts.format_text({
            "fetched_at": "2026-10-15T00:00:00Z",
            "error": None,
            "providers": [accounts.normalize_provider(_provider())],
        })
        self.assertIn("Claude — person@example.com — Max", text)
        self.assertIn("Session: 29% used", text)
        self.assertNotIn("token", text.lower())

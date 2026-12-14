# Agent handoff

## Objective

Personal fork of [phuryn/claude-usage](https://github.com/phuryn/claude-usage). The dashboard should show the accounts switched on in CodexBar (the app in `/Applications`), using CodexBar's command and its configured OpenRouter management key for read-only activity requests. Never log or persist the key.

Acceptance: `claude-usage` runs this checkout, and the dashboard lists every enabled CodexBar account with the quota, balance, and recent spend CodexBar can provide.

Out of scope: pushing to GitHub, changing the Homebrew formula upstream, copying API keys into this repo.

## Upstream

As of 2026-12-14, origin is fyne4247/claude-usage and upstream is phuryn/claude-usage (v1.7.1, 3190288). The active local/dashboard branch builds on 9e6ee37 with eight personal commits over the older base. No local changes pushed or merged to main. Upstream added its own Codex scanner. Compare the two implementations before integrating upstream to avoid importing sessions twice.

Run `git fetch upstream` and `git log --oneline HEAD..upstream/main` to review new work. Keep personal changes on local/dashboard and test updates on a separate branch with a temporary CLAUDE_USAGE_DB. Pricing lives in cli.py and dashboard.py. Run `python3 -m unittest discover -s tests` to check parity.

## Where the command runs

- Source of truth: `~/Vibecoding/claude-usage`
- The Homebrew formula is pinned at 1.5.4 so `brew upgrade` does not replace it.
- `/opt/homebrew/Cellar/claude-usage/1.5.4/bin/claude-usage` execs this checkout's `cli.py`. Updated 2026-12-14. A brew reinstall would point the command back at the stock files. The pin is what prevents that.

## OpenRouter

The management key in pluginSecrets takes precedence over the spending key. The daily and model charts and CSV include the last 30 completed UTC days from the activity API. The rolling summary and account balance are never added again. Project and hourly views use local data only.

## DeepSeek

The website supplies a daily token count and cost. On covered dates the dashboard uses that total once and labels it as unsplit. Earlier dates use the available local records. The account card carries the website’s separate 30-day model spend.

## Chart filter

The first graph shows total tokens per day across selected models. Daily totals, cost, token categories and CSV use the same dated records and filters. Account summaries with no dated records do not contribute tokens. Local day boundaries use UTC. Costs come from reported amounts where available and otherwise use per-request API estimates. Older Claude transcripts are checked once for cache-write durations. Sessions without a recovered duration use the five-minute write estimate.

## NEXT ACTION

If the dashboard accounts are stale, run `claude-usage accounts` from this checkout. Do not unpin the Homebrew formula unless the shim is updated again afterward.

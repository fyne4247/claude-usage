# Agent handoff

## Objective

Personal fork of [phuryn/claude-usage](https://github.com/phuryn/claude-usage). The dashboard should show the accounts switched on in CodexBar (the app in `/Applications`), using CodexBar's own command so cookies and API keys stay in CodexBar.

Acceptance: `claude-usage` runs this checkout, and the dashboard lists every enabled CodexBar account with the quota, balance, and recent spend CodexBar can provide.

Out of scope: pushing to GitHub, changing the Homebrew formula upstream, copying API keys into this repo.

## Upstream

Latest release is v1.5.5. `origin/DEV` after that tag is only a maintainer note in `AGENTS.md`. No product update was merged.

## Where the command runs

- Source of truth: `/Users/fish4247/src/claude-usage`
- The Homebrew formula is pinned at 1.5.4 so `brew upgrade` does not replace it.
- `/opt/homebrew/Cellar/claude-usage/1.5.4/bin/claude-usage` execs this checkout's `cli.py`. Checked 2026-10-15. A brew reinstall would point the command back at the stock files. The pin is what prevents that.

## DeepSeek

The website supplies a daily token count and cost. On covered dates the dashboard uses that total once and labels it as unsplit. Earlier dates use the available local records. The account card carries the website’s separate 30-day model spend.

## Chart filter

The first graph shows total tokens per day across selected models. Daily totals, cost, token categories and CSV use the same dated records and filters. Account summaries with no dated records do not contribute tokens. Local day boundaries use UTC. Costs come from reported amounts where available and otherwise use per-request API estimates. Older Claude transcripts are checked once for cache-write durations. Sessions without a recovered duration use the five-minute write estimate.

## NEXT ACTION

If the dashboard accounts are stale, run `claude-usage accounts` from this checkout. Do not unpin the Homebrew formula unless the shim is updated again afterward.

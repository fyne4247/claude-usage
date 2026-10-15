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

Local charts estimate DeepSeek calls saved in Claude Code logs. CodexBar's DeepSeek card is the website total for the same login. The local calls are a subset of that website total. The two dollar amounts are shown separately and are not added together.

## Chart filter

The dashboard opens with every provider selected. Account cards sit between the hourly chart and the model/project charts, in two rows of three equal boxes that scroll inside themselves. The daily token chart and the Total Tokens number include every selected model, including models without a price. Estimated cost is a separate chart. It uses a known price or a cost the account reported. DeepSeek's per-model spend is listed in Cost by Model and is not added again on top of the website daily total. Mistral, OpenRouter, and DeepSeek daily tokens and model rows are added to the daily and model charts. Local DeepSeek log rows are left out only on days the website total already covers. Older DeepSeek days stay in the charts. Cache reads on the cards are Claude, Codex, Grok, and those older DeepSeek days. Cache writes are Claude only. DeepSeek website days stay in Input because the website does not split cache.

## NEXT ACTION

If the dashboard accounts are stale, run `claude-usage accounts` from this checkout. Do not unpin the Homebrew formula unless the shim is updated again afterward.

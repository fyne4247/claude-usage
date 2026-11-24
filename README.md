# Claude Code Usage Dashboard

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=flat-square)](LICENSE)
[![claude-code](https://img.shields.io/badge/claude--code-black?style=flat-square)](https://claude.ai/code)
[![Companion: burnstop](https://img.shields.io/badge/companion-burnstop-blue?style=flat-square)](https://github.com/phuryn/burnstop)

**Pro and Max subscribers get a progress bar. This gives you the full picture.**

Claude Code, Codex, and Grok Build write detailed usage logs locally — token counts, models, sessions, projects — regardless of your plan. This dashboard reads those logs and turns them into charts and estimated token costs. Works on API, Pro, and Max plans.

![Claude Usage Dashboard](docs/screenshot.png)

Available as a **web app** (`python cli.py dashboard`) and as a [**VS Code extension**](https://marketplace.visualstudio.com/items?itemName=PawelHuryn.claude-usage-phuryn).

**Created by:** [The Product Compass Newsletter](https://www.productcompass.pm)

---

## What this tracks

Works on **API, Pro, and Max plans** — Claude Code writes local usage logs regardless of subscription type. This tool reads those logs and gives you visibility that Anthropic's UI doesn't provide.

Captures usage from:
- **Claude Code CLI** (`claude` command in terminal)
- **VS Code extension** (Claude Code sidebar)
- **Dispatched Code sessions** (sessions routed through Claude Code)
- **Codex CLI** (local rollout and token-usage records)
- **Grok Build** (local session update and turn-usage records)

**Not captured:**
- **Cowork sessions** — these run server-side and do not write local JSONL transcripts

---

## Requirements

- Python 3.8+
- No third-party packages — uses only the standard library (`sqlite3`, `http.server`, `json`, `pathlib`)

> Anyone running Claude Code already has Python installed.

## Quick Start

No `pip install`, no virtual environment, no build step.

### macOS / Linux (Homebrew)
```
brew tap phuryn/claude-usage https://github.com/phuryn/claude-usage
brew install phuryn/claude-usage/claude-usage
claude-usage dashboard
```

> Homebrew has disabled installing a formula from an arbitrary raw URL, so tap the repo first (thanks @adrianlungu for the working incantation in #46).

After install, the `claude-usage` command is on your `PATH` and accepts the same subcommands as `python cli.py` (`scan`, `today`, `stats`, `dashboard`).

### Any OS (uv tool / pipx)
```
uv tool install git+https://github.com/phuryn/claude-usage
claude-usage dashboard
```

Installs the `claude-usage` command without a clone (works with [`pipx`](https://pipx.pypa.io/) too: `pipx install git+https://github.com/phuryn/claude-usage`). The tool stays dependency-free — this only adds packaging metadata, no third-party runtime deps (#144).

### macOS / Linux (clone)
```
git clone https://github.com/phuryn/claude-usage
cd claude-usage
python3 cli.py dashboard
```

### Windows
```
git clone https://github.com/phuryn/claude-usage
cd claude-usage
python cli.py dashboard
```

### Docker
```
git clone https://github.com/phuryn/claude-usage
cd claude-usage
bash scripts/run-docker.sh
```

Opens the dashboard at **http://localhost:9898**.

The script builds the image, then runs the container with:
- `~/.claude` mounted **read-only** — the container can read your transcripts but cannot modify them
- A named Docker volume (`claude-usage-data`) for the SQLite database — persisted across restarts, isolated from your home directory

---

## Usage

> On macOS/Linux, use `python3` instead of `python` in all commands below. If you installed via Homebrew, replace `python cli.py` with `claude-usage`.

```
# Scan JSONL files and populate the database (~/.claude/usage.db)
python cli.py scan

# Show today's usage summary by model (in terminal)
python cli.py today

# Show the last 7 days (per-day breakdown + by-model totals)
python cli.py week

# Show all-time statistics (in terminal)
python cli.py stats

# Scan + open browser dashboard at http://localhost:8080
python cli.py dashboard

# Custom host and port
python cli.py dashboard --host 0.0.0.0 --port 9000

# Environment variables are also supported
HOST=0.0.0.0 PORT=9000 python cli.py dashboard

# Scan a custom projects directory
python cli.py scan --projects-dir /path/to/transcripts
```

The scanner is incremental — it tracks each file's path and modification time, so re-running `scan` is fast and only processes new or changed files.

By default, the scanner checks both `~/.claude/projects/` and the Xcode Claude integration directory (`~/Library/Developer/Xcode/CodingAssistant/ClaudeAgentConfig/projects/`), plus Codex's `~/.codex/sessions/` and `~/.codex/archived_sessions/` directories and Grok Build's `~/.grok/sessions/` directory. Missing directories are skipped. Use `--projects-dir` to scan a custom Claude projects location instead.

---

## How it works

Claude Code writes one JSONL file per session to `~/.claude/projects/`. Each line is a JSON record; `assistant`-type records contain:
- `message.usage.input_tokens` — raw prompt tokens
- `message.usage.output_tokens` — generated tokens
- `message.usage.cache_creation_input_tokens` — tokens written to prompt cache
- `message.usage.cache_read_input_tokens` — tokens served from prompt cache
- `message.model` — the model used (e.g. `claude-sonnet-4-6`)

`scanner.py` parses those files and stores the data in a SQLite database at `~/.claude/usage.db`.

Codex rollout files contain per-event token deltas and rate-limit snapshots. `codex_usage.py` imports those records incrementally into the same database, deduplicating history copied into resumed or forked rollouts by turn ID and cumulative usage checkpoint. Codex reports cache reads and writes as subsets of `input_tokens`; the shared reporting views split them into disjoint ordinary-input, cache-read, and cache-write buckets so charts and totals do not add the same tokens twice. Grok Build's `updates.jsonl` files contain `turn_completed` usage records and use the same inclusive-input normalization; `grok_usage.py` imports their token counts and any server-reported cost ticks.

`dashboard.py` serves a single-page dashboard on `localhost:8080` with Chart.js charts (loaded from CDN). It auto-refreshes every 30 seconds and supports model filtering and a date-range dropdown with bookmarkable URLs. A sticky section nav jumps between sections, and every chart/table can be collapsed (remembered across reloads). The bind address and port can be configured with the `--host` and `--port` flags, or the `HOST` and `PORT` environment variables (defaults: `localhost`, `8080`).

**Total Token Usage per Day** combines local Claude, Codex and Grok records with dated account usage from DeepSeek, Mistral and OpenRouter when available. The line follows the selected models and dates. A gap marks a day without records. The breakdown and CSV keep a provider’s unsplit total in its own column. On days covered by the DeepSeek website, the dashboard uses that total once.

**Export CSV** downloads the daily rows behind the token and cost charts for the selected dates and models. The CSV buttons on individual tables download their full filtered results. **Save PNG** downloads an image of the dashboard, and **Save PDF** opens the browser's print dialog. Choose **Save as PDF** there. Both visual exports use the current filters, expanded sections, and visible table rows.

To keep usage grouped after moving a project, put its working-directory aliases in `~/.claude/usage-project-aliases.json`. The file is a JSON object mapping absolute or `~/` paths to project labels. Append `/**` to a path to include its subdirectories. For example, `{"~/old-work/example/**": "projects/example"}` applies that label when the scanner imports work from the old location.

---

## Cost estimates

The dashboard uses costs reported by accounts and Grok when available. For other local usage it estimates a standard API equivalent per request using the recorded model. Prices can differ from subscription charges, promotional offers and paid speed tiers. A model with no known price still contributes to token totals. Its daily CSV cost is blank.

Claude one-hour cache writes cost twice the base input rate. The scanner recovers the duration from older transcripts where available. Writes without a recorded duration use the five-minute estimate. GPT-6 and GPT-5.6 requests above 272,000 input tokens use the long-context rates. DeepSeek estimates use the dated V4 rates and peak windows. The dashboard keeps the provider’s reported daily cost whenever available. [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing) · [OpenAI pricing](https://developers.openai.com/api/docs/pricing) · [DeepSeek pricing](https://api-docs.deepseek.com/quick_start/pricing/) · [xAI cost reporting](https://docs.x.ai/developers/cost-tracking)

| Model | Input | Output | Cache Write | Cache Read |
|-------|-------|--------|------------|-----------|
| claude-fable-5-2 | $8 | $40 | $10 | $0.20 |
| claude-fable-5-1 | $10 | $50 | $12.50 | $0.25 |
| claude-opus-5-5 | $4 | $20 | $5 | $0.20 |
| claude-opus-5 | $5 | $25 | $6.25 | $0.50 |
| claude-sonnet-5-5 | $2 | $10 | $2.50 | $0.10 |
| claude-sonnet-5 | $2 | $10 | $2.50 | $0.20 |
| claude-haiku-5-5 (up to 100k prompt tokens) | $0.10 | $0.50 | $0.125 | $0.01 |
| claude-fable-5 | $10.00/MTok | $50.00/MTok | $12.50/MTok | $1.00/MTok |
| claude-mythos-5 | $10.00/MTok | $50.00/MTok | $12.50/MTok | $1.00/MTok |
| claude-opus-4-8 | $5.00/MTok | $25.00/MTok | $6.25/MTok | $0.50/MTok |
| claude-opus-4-7 | $5.00/MTok | $25.00/MTok | $6.25/MTok | $0.50/MTok |
| claude-opus-4-6 | $5.00/MTok | $25.00/MTok | $6.25/MTok | $0.50/MTok |
| claude-sonnet-4-6 | $3.00/MTok | $15.00/MTok | $3.75/MTok | $0.30/MTok |
| claude-haiku-4-5 | $1.00/MTok | $5.00/MTok | $1.25/MTok | $0.10/MTok |

OpenAI standard rates per million tokens for short requests are shown below.

| Model | Input | Output | Cache Write | Cache Read |
|-------|-------|--------|------------|-----------|
| gpt-6.2-astra | $8 | $40 | $10 | $0.40 |
| gpt-6.2-sol / gpt-6.1-sol | $2 | $10 | $2.50 | $0.10 |
| gpt-6.1-terra | $1 | $5 | $1.25 | $0.05 |
| gpt-6-sol | $2 | $10 | $2.50 | $0.20 |
| gpt-6-luna | $0.10 | $0.50 | $0.125 | $0.01 |
| gpt-6-astra | $10.00/MTok | $50.00/MTok | $12.50/MTok | $1.00/MTok |
| gpt-5.6-sol | $4.00/MTok | $20.00/MTok | $5.00/MTok | $0.40/MTok |
| gpt-5.6-terra | $2.00/MTok | $12.00/MTok | $2.50/MTok | $0.20/MTok |
| gpt-5.6-luna | $0.20/MTok | $1.20/MTok | $0.25/MTok | $0.02/MTok |
| gpt-5.5 | $5.00/MTok | $30.00/MTok | n/a | $0.50/MTok |
| gpt-5.4 | $2.50/MTok | $15.00/MTok | n/a | $0.25/MTok |
| gpt-5.4-mini | $0.75/MTok | $4.50/MTok | n/a | $0.075/MTok |

Grok Build uses the recorded cost when available. Its fallback rates per million tokens are shown below.

| Model | Input | Output | Cache Write | Cache Read |
|-------|-------|--------|------------|-----------|
| grok-4.5 / grok-4.5-build | $2.00/MTok | $6.00/MTok | n/a | $0.30/MTok |
| grok-build-0.1 | $1.00/MTok | $2.00/MTok | n/a | $0.20/MTok |

> **Note:** These are API prices. If you use Claude Code via a Max or Pro subscription, your actual cost structure is different (subscription-based, not per-token).

---

## VS Code extension

If you'd rather see the dashboard inside your editor, the same UI is available as a VS Code extension. Same data, same charts, embedded as an activity-bar sidebar.

[**Install from the VS Code Marketplace →**](https://marketplace.visualstudio.com/items?itemName=PawelHuryn.claude-usage-phuryn)

[**See in Open VSX Registry →**](https://open-vsx.org/extension/PawelHuryn/claude-usage-phuryn)

![VS Code extension — daily usage](docs/usage1.png)
![VS Code extension — hourly + projects](docs/usage2.png)

The Python sources are bundled inside the `.vsix`, so the only end-user requirement is **Python 3.8+ on your `PATH`**. After install, click the gauge icon in the activity bar — the server spawns automatically and the dashboard renders in the sidebar.

See [vscode-extension/README.md](vscode-extension/README.md) for settings, commands, discovery order, and local-install instructions.

---

## Files

| File | Purpose |
|------|---------|
| `scanner.py` | Parses JSONL transcripts, writes to `~/.claude/usage.db` |
| `dashboard.py` | HTTP server + single-page HTML/JS dashboard |
| `cli.py` | `scan`, `today`, `stats`, `dashboard` commands |
| `Formula/claude-usage.rb` | Homebrew formula — install with `brew tap phuryn/claude-usage` then `brew install phuryn/claude-usage/claude-usage` |
| `vscode-extension/` | VS Code extension — embeds the dashboard inside VS Code |
| `Dockerfile` | Container image definition |
| `scripts/run-docker.sh` | Build and run the dashboard in Docker with a read-only `~/.claude` mount |

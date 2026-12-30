# agentic-code-review-bot

An AI code reviewer for Python pull requests that will try to disprove its own findings before showing them, for developers who have stopped reading noisy review bots.

> **Status:** in progress, phase 0 of 12. **The reviewer doesn't exist yet.** What works today is the project's foundation: a command that installs and prints its version, checks on every pull request, and an ordered list of the work ahead. Everything marked **planned** below is a design, not a result.

## Why this exists

Automated code reviewers tend to fail in one of two ways. Some raise so many small or wrong complaints that people stop reading them, and then the one comment about lost data or an open door goes unread too. Others stay quiet, and nobody can tell whether the code is fine or the tool gave up.

This project is about earning the reader's attention. **Every finding will have to survive a second agent that tries to disprove it. Critical problems will always stay in view, however unsure the bot is. And a serious claim should come with proof: a test that fails because of the bug.** When a review is cut short, it will say so instead of reporting that all is well.

## Tech stack at a glance

**In use now**

| Technology | Version | Why it was chosen |
|---|---|---|
| Python | 3.13 | The language of the bot and of the code it will review |
| uv | 0.14.0 | Installs Python and the exact locked packages with one command |
| Pydantic, pydantic-settings | 2.14.4, 2.16.4 | One typed settings object, read once at start-up |
| pytest, Ruff, ty | 9.2.0, 0.17.8, 1.5.0 | Tests, lint and format, type checks |
| GitHub Actions | hosted | Runs every check on each pull request |
| gitleaks, zizmor | 8.30.1, 1.33.1 | Block committed secrets, audit the workflow itself |
| beads (`bd`) | 1.4.2 | Tracks the phases inside the repo |

**Planned**

| Technology | Version | What it is for |
|---|---|---|
| Claude Agent SDK | 0.2.205 | Runs the three agents, with spending caps and without a shell |
| Docker | | A locked container without network access, where the generated tests run |
| httpx2 | 2.18.4 | Posts the review to GitHub |
| structlog | 26.1.0 | Logs that never hold keys |
| Hypothesis | 6.179.0 | Checks by the hundred that no mix of answers can hide a critical bug |

## How it will work (planned)

```mermaid
flowchart TB
  accTitle: How one review will run
  PR["Pull request: the change, and the code before and after"] --> F["Find: one agent looks widely"]
  F --> G["Gate: code checks that the cited lines exist"]
  G --> V["Verify: a fresh agent tries to disprove each finding"]
  V --> T["Write a test for critical and high findings"]
  T --> S["Prove: run it on both versions in a locked container"]
  S --> P["Policy: code sets the severity and picks a place"]
  P --> A["Alert: critical"]
  P --> I["Comment on the line: at most 5"]
  P --> D["Digest: the rest, criticals first"]
  P --> L["Log: never a critical"]
```

- **The model reports facts, and code decides.** The agents say what breaks and what sets it off. A fixed table turns that into a severity, so text in a pull request can't talk the bot into a milder one directly.
- **Proof means running it.** A generated test runs on the pull request and on the code before it. If it fails only on the new code, the change broke something.
- **Keys and untrusted code stay apart.** Whatever holds the API key will never run the pull request's code, and whatever runs that code will have no key.
- **It only advises.** The bot won't approve or merge anything, and isn't meant to replace a human reviewer. It is a portfolio project for one developer's own Python repositories.
- **A review starts when the owner asks,** with a `/bot-review` comment, because each one costs money.

Development runs on a free, scripted stand-in for the model. **There are no measured results yet:** a later phase will test the bot on known bugs and harmless changes, and publish what it misses and what it makes up.

## Setup (WSL)

Run these in a WSL terminal (open a new one after installing uv), with the clone in your WSL home directory rather than under `/mnt/c`.

```bash
curl -LsSf https://astral.sh/uv/0.14.0/install.sh | sh   # once, unless `uv --version` says 0.14.0
git clone https://github.com/seanreed1111/agentic-code-review-bot.git
cd agentic-code-review-bot
uv sync
```

## Usage

```bash
uv run review-bot --version
```

That is all it does so far.

| Setting | Default | What it does |
|---|---|---|
| `REVIEW_BOT_ALLOWS_PAID_CALLS` | `false` | Will let commands call Claude, which costs money. Nothing calls a model yet, so it has no effect today |

Settings come from environment variables or from one file, `~/.config/review-bot/env`. The bot never reads a `.env` file in the folder it runs in: that folder will hold other people's code, and a pull request could use the file to change the bot's settings.

## Testing and CI

```bash
uv run ruff check && uv run ruff format --check
uv run ty check
uv run pytest
```

The tests are free and run offline. One of them puts a `.env` file in the current folder and checks that it changes nothing. Another looks for the usual ways to read environment variables outside the settings object, and fails the build if it finds one. GitHub Actions runs the same checks on every pull request, scans the full history for secrets with gitleaks and audits its own workflow with zizmor. Fake secrets in tests must contain `FAKEFAKEFAKE`. Each run makes up realistic keys and checks that gitleaks catches them, and that it lets a marked fake one through.

### Following the work

The phases are tracked with [beads](https://github.com/gastownhall/beads), in [`.beads/issues.jsonl`](.beads/issues.jsonl). With Node.js installed:

```bash
npm install -g @beads/bd@1.4.2
bd bootstrap --yes           # loads the issues; `bd ready` then lists the next steps
bd hooks install --beads     # git hooks, including a gitleaks scan of every commit
```

[AGENTS.md](AGENTS.md) has the rules for coding agents that work here.

## License

MIT, see [LICENSE](LICENSE).

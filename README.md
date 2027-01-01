# agentic-code-review-bot

An AI code reviewer for Python pull requests that will try to disprove its own findings before showing them, for developers who have stopped reading noisy review bots.

> **Status:** in progress, phase 1 of 12. **No AI model is connected yet.** What works today is everything around it: the bot reads a change from git, checks every line a finding cites, works out how serious each finding is, and prints a report that keeps critical ones in view. The findings themselves are read from a file. Everything marked **planned** below is a design, not a result.

## Why this exists

Automated code reviewers tend to fail in one of two ways. Some raise so many small or wrong complaints that people stop reading them, and then the one comment about lost data or an open door goes unread too. Others stay quiet, and nobody can tell whether the code is fine or the tool gave up.

This project is about earning the reader's attention. **Critical problems always stay in view, however unsure the bot is, and a review that was cut short says so instead of reporting that all is well.** Those two rules work today. Next, every finding will have to survive a second agent that tries to disprove it, and a serious claim should come with proof: a test that fails because of the bug.

## Tech stack at a glance

**In use now**

| Technology | Version | Why it was chosen |
|---|---|---|
| Python | 3.13 | The language of the bot and of the code it will review |
| uv | 0.14.0 | Installs Python and the exact locked packages with one command |
| Pydantic, pydantic-settings | 2.14.4, 2.16.4 | One typed settings object, read once at start-up |
| git | tested with 2.43 | Changes and files are read from commits, never from the working folder |
| pytest, pytest-asyncio, Ruff, ty | 9.2.0, 1.5.0, 0.17.8, 1.5.0 | Tests, lint and format, type checks |
| Hypothesis | 6.179.0 | Checks by the hundred that no mix of answers can hide a critical bug |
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

## How it works

```mermaid
flowchart TB
  accTitle: How one review runs, and which steps are planned
  PR["Pull request: the change, and the code before and after"] --> F["Find: one agent looks widely (planned)"]
  F --> G["Gate: code checks that the cited lines exist"]
  G --> V["Verify: a fresh agent tries to disprove each finding (planned)"]
  V --> T["Write a test for critical and high findings (planned)"]
  T --> S["Prove: run it on both versions in a locked container (planned)"]
  S --> P["Policy: code sets the severity and picks a place"]
  P --> A["Alert: critical"]
  P --> I["Comment on the line: at most 5"]
  P --> D["Digest: the rest, criticals first"]
  P --> L["Log: never a critical"]
```

Today the four planned steps are played by a file that holds their answers, so the rest can be built and tested for free.

- **Facts in, decision by code.** A finding says what breaks and what sets it off. A fixed table turns that into a severity, and another picks where it is shown. No model gets to choose either.
- **A critical finding is never dropped.** Not by a second opinion, a failed test, a comment limit or a wrong line number. At worst it sits on top of the digest, outside the fold, marked as disputed, unproven or not located.
- **A citation has to be real.** A finding quotes the line it is about, and the bot looks that line up in the commit. If it isn't there, the finding loses its place in the report, unless it could be critical.
- **The pull request can't change the rules.** They are read from the commit it started from.
- **Proof means running it (planned).** A generated test runs on the pull request and on the code before it. If it fails only on the new code, the change broke something.
- **Keys and untrusted code stay apart (planned).** Whatever holds the API key will never run the pull request's code, and whatever runs that code will have no key.
- **It only advises.** The bot won't approve or merge anything, and isn't meant to replace a human reviewer. It is a portfolio project for one developer's own Python repositories.
- **On GitHub, a review starts when the owner asks (planned),** with a `/bot-review` comment, because each one costs money.

**There are no measured results yet:** a later phase will test the bot on known bugs and harmless changes, and publish what it misses and what it makes up.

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
uv run review-bot demo
```

The demo reviews a made-up pull request with five findings and shows where each one goes. These are the first line of its report and the list at the end, which only the demo prints:

```text
**2 critical, 1 inline, 1 in the digest, 1 held back.**

finding  lane            severity  where
f1       alert           critical  archive.py:14
f5       digest, on top  critical  archive.py:20
f2       inline          high      pages.py:8
f3       digest          medium    pages.py:21
f4       held back       medium    pages.py:15
```

The demo calls no model and runs no test: the answers come from [`examples/pages/findings.json`](examples/pages/findings.json). To run the same review on your own branches, write a file in that format and, inside your repository:

```bash
review-bot review --base main --head my-branch --findings findings.json
```

(From this clone, `uv run --project ~/agentic-code-review-bot review-bot review ...` does it without installing anything.) The report is Markdown on standard output. The exit code is 0 for a finished review, whatever it found, 1 for an unfinished one and 2 if it couldn't start. Each review leaves a folder that only you can open, with a file for every step, so you can see why a finding landed where it did.

| Lane | What goes there |
|---|---|
| Alert | Critical findings that the second check agrees with, or that a test shows |
| Inline | High findings in the changed code that are backed up, 5 at most |
| Digest | Every other critical on top and open to view. The rest is folded |
| Held back | Counted in the report, kept in the folder. Never a critical |

| Setting | Default | What it does |
|---|---|---|
| `REVIEW_BOT_ALLOWS_PAID_CALLS` | `false` | Will let commands call Claude, which costs money. Nothing calls a model yet, so it has no effect today |
| `REVIEW_BOT_INLINE_COMMENT_CAP` | `5` | How many findings may be inline. The rest go to the digest |
| `REVIEW_BOT_RUNS_DIR` | `~/.local/state/review-bot/runs` | Where each review leaves its folder |

Settings come from environment variables or from one file, `~/.config/review-bot/env`. The bot never reads a `.env` file in the folder it runs in: that folder will hold other people's code, and a pull request could use the file to change the bot's settings.

A reviewed repository can set one rule, in a `.review-bot.toml` file on its main branch. `wrong_result_is_critical = true` makes a wrong result count as critical, for code where a wrong number is the serious failure.

## Testing and CI

```bash
uv run ruff check && uv run ruff format --check
uv run ty check
uv run pytest
```

The tests are free and run offline. The main one tries mixes of answers, bad citations and rules, and fails if a critical finding ever leaves the alert lane or the top of the digest. Others run whole reviews of small git repositories, and run the demo's own tests to check that its recorded results are true. One puts a `.env` file in the current folder and checks that it changes nothing. Another looks for the usual ways to read environment variables outside the settings object, and fails the build if it finds one. GitHub Actions runs the same checks on every pull request, scans the full history for secrets with gitleaks and audits its own workflow with zizmor. Fake secrets in tests must contain `FAKEFAKEFAKE`. Each run makes up realistic keys and checks that gitleaks catches them, and that it lets a marked fake one through.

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

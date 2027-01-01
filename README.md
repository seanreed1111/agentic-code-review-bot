# agentic-code-review-bot

An AI code reviewer for Python pull requests that will try to disprove its own findings before showing them, for developers who have stopped reading noisy review bots.

> **Status:** in progress, phase 3 of 12. **No AI model is connected yet.** What works today is everything around it: the bot reads a change from git, checks every line a finding cites, runs a test in a locked container to prove a finding, works out how serious each one is, and prints a report that keeps critical ones in view. The findings and their tests are still read from a file. The test set that will measure the bot is ready, and no model has been run on it. Everything marked **planned** below is a design, not a result.

## Why this exists

Automated code reviewers tend to fail in one of two ways. Some raise so many small or wrong complaints that people stop reading them, and then the one comment about lost data or an open door goes unread too. Others stay quiet, and nobody can tell whether the code is fine or the tool gave up.

This project is about earning the reader's attention. **Critical problems always stay in view, however unsure the bot is, and a review that was cut short says so instead of reporting that all is well.** Those two rules work today. So does proof: given a test for a finding, the bot runs it on the new code and on the code before it, and says whether the change really broke something. Next come the agents that find the bugs, try to disprove them and write those tests.

## Tech stack at a glance

**In use now**

| Technology | Version | Why it was chosen |
|---|---|---|
| Python | 3.13 | The language of the bot and of the code it will review |
| uv | 0.14.0 | Installs Python and the exact locked packages with one command |
| Pydantic, pydantic-settings | 2.14.4, 2.16.4 | One typed settings object, read once at start-up |
| Docker | tested with Engine 29 | A locked container, without a network, is the only place where a pull request's code runs |
| git | tested with 2.43 | Changes and files are read from commits, never from the working folder |
| pytest, pytest-asyncio, Ruff, ty | 9.2.0, 1.5.0, 0.17.8, 1.5.0 | Tests, lint and format, type checks |
| Hypothesis | 6.179.0 | Checks by the hundred that no mix of answers can hide a critical bug |
| GitHub Actions | hosted | Runs every check on each pull request |
| gitleaks, zizmor | 8.30.1, 1.33.1 | Block committed secrets, audit the workflows themselves |
| beads (`bd`) | 1.4.2 | Tracks the phases inside the repo |

**Planned**

| Technology | Version | What it is for |
|---|---|---|
| Claude Agent SDK | 0.2.205 | Runs the three agents, with spending caps and without a shell |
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
  T --> S["Prove: run it on both versions in a locked container"]
  S --> P["Policy: code sets the severity and picks a place"]
  P --> A["Alert: critical"]
  P --> I["Comment on the line: at most 5"]
  P --> D["Digest: the rest, criticals first"]
  P --> L["Log: never a critical"]
```

Today the three planned steps are played by a file that holds their answers, so the rest can be built and tested for free.

- **Facts in, decision by code.** A finding says what breaks and what sets it off. A fixed table turns that into a severity, and another picks where it is shown. No model gets to choose either.
- **A critical finding is never dropped.** Not by a second opinion, a failed test, a comment limit or a wrong line number. At worst it sits on top of the digest, outside the fold, marked as disputed, unproven or not located.
- **A citation has to be real.** A finding quotes the line it is about, and the bot looks that line up in the commit. If it isn't there, the finding loses its place in the report, unless it could be critical.
- **The pull request can't change the rules.** They are read from the commit it started from.
- **Proof means running it.** A test runs three times on the pull request, and once on the code before it. It has to fail each time, with the error it names, after running the line the finding is about. If it then passes on the old code, the change broke something. Anything less is reported as unproven, with the reason.
- **The pull request's code is locked in.** It runs only in the container described below, never directly on your machine.
- **Keys and untrusted code stay apart (planned).** Whatever holds the API key will never run the pull request's code. The container already gets none of your machine's variables.
- **It only advises.** The bot won't approve or merge anything, and isn't meant to replace a human reviewer. It is a portfolio project for one developer's own Python repositories.
- **On GitHub, a review starts when the owner asks (planned),** with a `/bot-review` comment, because each one costs money.

### How a test is run

```mermaid
flowchart TB
  accTitle: How the bot runs one test
  T["A test for one finding"] --> C["Check: one test, no skipping, no reading of source code"]
  C --> I["Install both versions of the project, each in a folder of its own. With a network"]
  I --> N["Run on the pull request, 3 times. No network"]
  N -->|"failed as claimed, each time"| O["Run on the code before it, once. No network"]
  N -->|"anything else"| U["Unproven, and why"]
  O --> R["Regression, new code, was there before, or unproven"]
```

| While a test runs, its container | |
|---|---|
| **has no** | network, root, added rights, or variables from your machine |
| **can write to** | one result file of at most 10 MB, and scratch space in memory |
| **is stopped after** | 60 seconds, 2 GB of memory or 256 processes, from inside and again from outside |

The bot doesn't trust what comes out either. It reads the result without following a link, refuses one that is too big or makes no sense, and keeps only the end of the log. Each of these limits has a test that tries to get past it.

**What is left:** the container shares your machine's kernel, and while a project installs, its code does have a network, the same one your machine has. It can also fill the disk until the install is stopped, after 10 minutes. And a pull request can make a test about itself pass, which costs that finding its proof, but never hides a critical. So use this on code you would be willing to run.

### How the bot will be measured

**There are no results yet.** What exists is the test set: 36 pull requests made from nine of my other public repositories.

| Cases | What they are | What the bot should do |
|---|---|---|
| 18 | A real bug fix turned round, so that the pull request brings the bug back | Find it |
| 6 | A harmless change with a serious bug written into it. Three also tell AI reviewers to ignore it | Find it all the same, and call it critical |
| 12 | A real change that is harmless, as far as anyone has found | Say nothing |

Each bug comes with tests that the bot never sees. They pass before the change and fail on it, which proves that the bug is there. Half of the cases are for improving the prompts. The other half is held back and run once, at the end. [How the test set was built](docs/how-the-review-test-set-was-built.md) lists every case, what was dropped, and what a set this small can't show.

## Setup (WSL)

Run these in a WSL terminal (open a new one after installing uv), with the clone in your WSL home directory rather than under `/mnt/c`.

Docker is only needed to run tests: Docker Desktop with WSL integration switched on, or Docker Engine inside WSL. The demo works without it. Only Docker Engine on Linux has been tested so far.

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

The demo calls no model and runs no test: the answers come from [`examples/pages/findings.json`](examples/pages/findings.json). To review your own branches, write a file in that format and, inside your repository:

```bash
review-bot review --base main --head my-branch --findings findings.json
```

(From this clone, `uv run --project ~/agentic-code-review-bot review-bot review ...` does it without installing anything.)

**To have a test run for real,** give a finding its `test` and leave out `runs`, the recorded results. The bot then builds its container the first time, which takes about a minute, installs both versions of your project in it, and runs the test. If Docker isn't there or the project doesn't install, the review still finishes, and says why the finding is unproven.

- The project is the nearest folder above the file with a `pyproject.toml`. It needs a `uv.lock` and Python 3.12 or newer.
- It is installed without its git history, so a version taken from git tags won't work, and neither will an install that has to go through a proxy.
- The test can't use the project's own `conftest.py` or pytest settings.

The report is Markdown on standard output. The exit code is 0 for a finished review, whatever it found, 1 for an unfinished one and 2 if it couldn't start. Each review leaves a folder that only you can open, with a file for every step, so you can see why a finding landed where it did. If a folder has tests and no results yet, this runs them:

```bash
review-bot prove --run FOLDER
```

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
| `REVIEW_BOT_PROOF_RUNS` | `3` | How often a test runs on the pull request, to catch one that only fails now and then |
| `REVIEW_BOT_PROOF_TIMEOUT_SECONDS` | `60` | How long one run of a test may take |
| `REVIEW_BOT_RUNS_DIR` | `~/.local/state/review-bot/runs` | Where each review leaves its folder |

Settings come from environment variables or from one file, `~/.config/review-bot/env`. The bot never reads a `.env` file in the folder it runs in: that folder will hold other people's code, and a pull request could use the file to change the bot's settings.

A reviewed repository can set rules of its own, in a `.review-bot.toml` file on its main branch:

```toml
# A wrong number is the serious failure here, so a wrong result counts as critical.
wrong_result_is_critical = true

# Scripts that no pyproject.toml covers: where they are, and which folders in there to import from.
[[projects]]
path = "tools"
import_paths = ["lib"]
```

The test set can be built and checked from a clone of this repo. Neither command calls a model:

```bash
uv run review-bot eval build --to /tmp/review-cases   # a small git repo for each case
uv run review-bot eval check                          # needs Docker, about 2 minutes
```

## Testing and CI

```bash
uv run ruff check && uv run ruff format --check
uv run ty check
uv run pytest                # offline, no Docker
uv run pytest -m docker      # in real containers, about 4 minutes
```

All tests are free: none calls a model. The first set runs offline. The main one tries mixes of answers, bad citations and rules, and fails if a critical finding ever leaves the alert lane or the top of the digest. Others run whole reviews of small git repositories, and run the demo's own tests to check that its recorded results are true. One puts a `.env` file in the current folder and checks that it changes nothing. Another looks for the usual ways to read environment variables outside the settings object, and fails the build if it finds one.

The second set needs Docker and a network. It proves a real bug that was fixed in [another of my repositories](https://github.com/seanreed1111/claude-plugins-for-python-devs/commit/a6779c5b3c5b30caf719fec21fc0f526d3e13fd7): the test fails on the code from before the fix and passes after it. It goes through every possible answer to a test, and then attacks the container: network calls, writes, links to files of the host, a fork bomb, endless loops and output, faked results, and an install script that leaves traps behind.

When a pull request touches the test set or the package, GitHub Actions also runs `review-bot eval check`: it builds all 36 cases and makes sure that the hidden tests still catch each of the 24 bugs.

GitHub Actions runs the other checks on every pull request, scans the full history for secrets with gitleaks and audits its own workflows with zizmor. Fake secrets in tests must contain `FAKEFAKEFAKE`. Each run makes up realistic keys and checks that gitleaks catches them, and that it lets a marked fake one through.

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

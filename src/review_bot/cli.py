"""The ``review-bot`` command. ``main()`` is the only place that reads configuration."""

import argparse
import asyncio
import io
import sys
import tempfile
from collections.abc import Sequence
from functools import partial
from pathlib import Path

from pydantic import ValidationError

from review_bot import __version__, demo
from review_bot.models import Review
from review_bot.pipeline import Reviewers, review
from review_bot.repo.git_repo import GitError, GitRepo
from review_bot.repo.rules import RulesError
from review_bot.run_folder import RunFolder
from review_bot.scripted import ScriptedStages, ScriptError, read_script
from review_bot.settings import Settings

FINISHED, UNFINISHED, CANT_START = 0, 1, 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="review-bot",
        description="Reviews Python pull requests and tries to disprove its own findings. "
        "In progress: findings come from a file, because no model is connected yet.",
    )
    parser.add_argument("--version", action="version", version=f"review-bot {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    reviewing = commands.add_parser(
        "review",
        help="review one branch against another, with findings from a file",
        description="Checks, ranks and reports the findings in a file against a change in the "
        "git repository you are in. Prints Markdown. Exit codes: 0 finished, whatever it found; "
        "1 unfinished; 2 couldn't start.",
    )
    reviewing.add_argument("--base", required=True, metavar="REF", help="what it merges into")
    reviewing.add_argument("--head", required=True, metavar="REF", help="the change to review")
    reviewing.add_argument(
        "--findings", required=True, type=Path, metavar="FILE", help="findings as JSON"
    )
    commands.add_parser(
        "demo",
        help="review a tiny made-up pull request, free and offline",
        description="Reviews the made-up pull request in examples/pages/. It calls no model and "
        "runs no test: every answer is read from a file.",
    )
    return parser


def format_settings_error(error: ValidationError) -> str:
    """Name each bad setting without repeating its value, which could be a secret."""
    lines = [
        f"  REVIEW_BOT_{'.'.join(str(part) for part in item['loc']).upper()}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    ]
    return "\n".join(["review-bot: these settings can't be used:", *lines])


async def run_review(
    settings: Settings, repo: GitRepo, base: str, head: str, findings: Path
) -> tuple[Review, str]:
    """Print the report to standard output, and where the files are to standard error."""
    text = await asyncio.to_thread(findings.read_text, encoding="utf-8")
    stages = ScriptedStages(read_script(text))
    source = (
        f"The findings, second checks and test results were read from {findings.name}: "
        "no model was called and no test was run."
    )
    done, folder = await review(
        repo,
        base,
        head,
        Reviewers(stages, stages, stages, stages, source),
        inline_cap=settings.inline_comment_cap,
        new_folder=partial(RunFolder.create, settings.runs_dir),
    )
    report = await asyncio.to_thread((folder.path / "report.md").read_text, encoding="utf-8")
    print(f"Run folder: {folder.path}", file=sys.stderr)
    return done, report


async def run_demo(settings: Settings) -> tuple[Review, str]:
    with tempfile.TemporaryDirectory(prefix="review-bot-demo-") as folder:
        repo = await demo.build_repo(Path(folder))
        findings = demo.recipe() / demo.FINDINGS
        done, report = await run_review(settings, repo, demo.BASE, demo.HEAD, findings)
    return done, f"{report}\n---\n\nWhere each finding went:\n\n{demo.where_each_went(done)}\n"


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):  # a terminal that isn't UTF-8 must not crash us
            stream.reconfigure(errors="backslashreplace")
    parser = build_parser()
    options = parser.parse_args(argv)
    try:
        settings = Settings()  # even without a command, a bad setting should fail at start-up
    except ValidationError as error:
        print(format_settings_error(error), file=sys.stderr)
        return CANT_START
    if options.command is None:
        parser.print_help()
        return FINISHED
    try:
        if options.command == "demo":
            done, report = asyncio.run(run_demo(settings))
        else:
            repo = GitRepo(Path.cwd())
            done, report = asyncio.run(
                run_review(settings, repo, options.base, options.head, options.findings)
            )
    except ScriptError as error:
        print(f"review-bot: the findings file can't be used:\n{error}", file=sys.stderr)
        return CANT_START
    except (GitError, RulesError, OSError, UnicodeDecodeError) as error:
        print(f"review-bot: {error}", file=sys.stderr)
        return CANT_START
    print(report, end="")
    return UNFINISHED if done.unfinished else FINISHED


if __name__ == "__main__":
    sys.exit(main())

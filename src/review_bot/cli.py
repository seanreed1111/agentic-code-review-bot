"""The ``review-bot`` command. ``main()`` is the only place that reads configuration."""

import argparse
import asyncio
import io
import signal
import sys
import tempfile
from collections.abc import Sequence
from functools import partial
from pathlib import Path

from pydantic import ValidationError

from review_bot import __version__, demo
from review_bot.evaluation.build import CHANGE, MAIN, Builder
from review_bot.evaluation.cases import (
    Case,
    CaseError,
    cases_folder,
    problems_between_halves,
    read_cases,
)
from review_bot.evaluation.check import Checked, check_cases, summary
from review_bot.models import ProofResult, Review, StageStatus
from review_bot.pipeline import Reviewers, prove_run, review
from review_bot.ports import OpenSandbox
from review_bot.proof.sandbox import DockerSandbox
from review_bot.repo.git_repo import GitError, GitRepo
from review_bot.repo.rules import RulesError
from review_bot.report import one_line, plain
from review_bot.run_folder import RunFolder, RunFolderError
from review_bot.scripted import ScriptedStages, ScriptError, read_script
from review_bot.settings import Settings

FINISHED, UNFINISHED, CANT_START, STOPPED = 0, 1, 2, 130
LOG_LINES = 30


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
        "git repository you are in. A test in the file that has no recorded result is run in a "
        "locked Docker container, which installs the project there first. Prints Markdown. Exit "
        "codes: 0 finished, whatever it found; 1 unfinished; 2 couldn't start.",
    )
    reviewing.add_argument("--base", required=True, metavar="REF", help="what it merges into")
    reviewing.add_argument("--head", required=True, metavar="REF", help="the change to review")
    reviewing.add_argument(
        "--findings", required=True, type=Path, metavar="FILE", help="findings as JSON"
    )
    proving = commands.add_parser(
        "prove",
        help="run the tests in a run folder, in a locked Docker container",
        description="Runs each test in the folder's tests.json on both versions of the code, in "
        "the git repository you are in, and writes proofs.json. Exit codes as for review.",
    )
    proving.add_argument("--run", required=True, type=Path, metavar="FOLDER", help="a run folder")
    commands.add_parser(
        "demo",
        help="review a tiny made-up pull request, free and offline",
        description="Reviews the made-up pull request in examples/pages/. It calls no model and "
        "runs no test: every answer is read from a file.",
    )
    add_eval_commands(commands.add_parser("eval", help="build and check the test set"))
    return parser


def add_eval_commands(parser: argparse.ArgumentParser) -> None:
    parser.description = (
        "The test set: known bugs and harmless changes from public repos, to measure the bot on. "
        "The cases are in evals/cases/, in a clone of this repo. Neither command calls a model."
    )
    commands = parser.add_subparsers(dest="eval_command", metavar="COMMAND", required=True)
    building = commands.add_parser(
        "build",
        help="make a small git repo for each case",
        description="Fetches the source commits from GitHub and makes a git repo for each case, "
        f"with the code before the change on {MAIN!r} and the change on {CHANGE!r}.",
    )
    building.add_argument("--to", required=True, type=Path, metavar="FOLDER", help="a new folder")
    checking = commands.add_parser(
        "check",
        help="check that each bug shows in its hidden tests",
        description="Builds the cases and runs the hidden tests of each bug in a locked Docker "
        "container: they have to pass before the change and fail on it. Also looks for words of a "
        "fix in its case. Exit codes: 0 all can be used, 1 some can't, 2 couldn't start.",
    )
    for command in (building, checking):
        command.add_argument(
            "--case",
            action="append",
            default=[],
            metavar="NAME",
            help="only this case. Can be given more than once",
        )


def format_settings_error(error: ValidationError) -> str:
    """Name each bad setting without repeating its value, which could be a secret."""
    lines = [
        f"  REVIEW_BOT_{'.'.join(str(part) for part in item['loc']).upper()}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    ]
    return "\n".join(["review-bot: these settings can't be used:", *lines])


def open_docker(settings: Settings) -> OpenSandbox:
    return partial(
        DockerSandbox.open,
        timeout_seconds=settings.proof_timeout_seconds,
        runs=settings.proof_runs,
    )


def list_proofs(status: StageStatus, proofs: dict[str, ProofResult]) -> str:
    lines = [f"{plain(id)}: {each.proof}. {plain(each.reason)}" for id, each in proofs.items()]
    if not status.is_complete:
        lines.append(f"Unfinished: {plain(status.reason or '')}")
    return "\n".join(lines or ["There was no test to run."]) + "\n"


async def run_review(
    settings: Settings, repo: GitRepo, base: str, head: str, findings: Path
) -> tuple[Review, str]:
    """Print the report to standard output, and where the files are to standard error."""
    text = await asyncio.to_thread(findings.read_text, encoding="utf-8")
    stages = ScriptedStages(read_script(text), open_docker(settings))
    source = (
        f"The findings and second checks were read from {findings.name}: no model was called. "
        "Tests without a recorded result go to a locked container."
        if stages.runs_tests
        else f"The findings, second checks and test results were read from {findings.name}: "
        "no model was called and no test was run."
    )
    done, folder = await review(
        repo,
        base,
        head,
        Reviewers(stages, stages, stages, stages.open_sandbox, source),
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


async def build_cases(cases: Sequence[Case], folder: Path) -> None:
    await asyncio.to_thread(folder.mkdir, parents=True)  # a new one, so no old case stays
    with tempfile.TemporaryDirectory(prefix="review-bot-sources-") as scratch:
        builder = Builder(Path(scratch))
        for case in cases:
            await builder.build(case, folder / case.name)
            print(f"{case.name}: built")


async def run_eval_check(settings: Settings, cases: Sequence[Case]) -> bool:
    """Print a line for each case as it is done, and a count at the end. True if all are fine."""
    checked: list[Checked] = []
    with tempfile.TemporaryDirectory(prefix="review-bot-eval-") as scratch:
        builder = Builder(Path(scratch) / "sources")
        async for each in check_cases(
            cases, builder, Path(scratch), timeout_seconds=settings.proof_timeout_seconds
        ):
            checked.append(each)
            print(show_checked(each), flush=True)
    between = problems_between_halves(cases)
    for problem in between:
        print(f"PROBLEM  {one_line(problem)}")
    print()
    for kind, (fine, all_of_them) in summary(checked).items():
        if all_of_them:
            print(f"{kind.replace('_', ' ')}: {fine} of {all_of_them} can be used")
    return not between and not any(each.problems for each in checked)


def show_checked(each: Checked) -> str:
    """What the container printed comes last, and is shown as it is: as text, line by line."""
    about = each.case.about
    severity = about.expected.severity if about.expected else "no bug"
    what = f"{each.case.name}  ({about.half.replace('_', ' ')}, {severity})"
    if not each.problems:
        plural = "" if each.tests == 1 else "s"
        shown = f", caught by {each.tests} hidden test{plural}" if each.tests else ""
        return f"ok       {what}{shown}"
    log = [f"    | {one_line(line)}" for line in each.log.splitlines()[-LOG_LINES:]]
    return "\n".join([f"PROBLEM  {what}", *(f"    {one_line(it)}" for it in each.problems), *log])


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
    # A polite request to stop is treated like Ctrl-C, so that containers are stopped as well.
    signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
    try:
        if options.command == "demo":
            done, report = asyncio.run(run_demo(settings))
        elif options.command == "prove":
            folder = RunFolder(options.run.absolute())
            repo = GitRepo(Path.cwd())
            status, proofs = asyncio.run(prove_run(repo, folder, open_docker(settings)))
            print(list_proofs(status, proofs), end="")
            return FINISHED if status.is_complete else UNFINISHED
        elif options.command == "eval":
            cases = read_cases(cases_folder(), options.case)
            if options.eval_command == "build":
                asyncio.run(build_cases(cases, options.to))
                return FINISHED
            return FINISHED if asyncio.run(run_eval_check(settings, cases)) else UNFINISHED
        else:
            repo = GitRepo(Path.cwd())
            done, report = asyncio.run(
                run_review(settings, repo, options.base, options.head, options.findings)
            )
    except KeyboardInterrupt:
        print("review-bot: stopped", file=sys.stderr)
        return STOPPED
    except ScriptError as error:
        print(f"review-bot: the findings file can't be used:\n{error}", file=sys.stderr)
        return CANT_START
    except (CaseError, GitError, RulesError, RunFolderError, OSError, UnicodeDecodeError) as error:
        print(f"review-bot: {error}", file=sys.stderr)
        return CANT_START
    print(report, end="")
    return UNFINISHED if done.unfinished else FINISHED


if __name__ == "__main__":
    sys.exit(main())

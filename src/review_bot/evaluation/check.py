"""Check the test set without a model: does each bug show, and does no case tell its answer?

The hidden tests of a bug have to pass on the code before the change and fail on the change. They
run in the locked container, like everything from a case.
"""

import ast
import asyncio
import io
import re
import tokenize
from collections.abc import AsyncGenerator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from review_bot.evaluation.build import Builder, Built, add_files
from review_bot.evaluation.cases import Case, CaseError, Kind
from review_bot.models import Outcome
from review_bot.ports import Target
from review_bot.proof.cited_code import find_symbol, parse
from review_bot.proof.docker import DockerProblem, ready_image
from review_bot.proof.sandbox import DockerSandbox, OwnTests
from review_bot.repo.diff import Change
from review_bot.repo.git_repo import GitCodeReader, GitError
from review_bot.repo.rules import RulesError, read_rules

CASES_AT_ONCE = 3
DOCUMENTS = {".md", ".rst", ".txt", ".jsonl"}
TEST_FILE = re.compile(r"(?:^|/)(?:tests?/|test_[^/]*\.py$|[^/]*_test\.py$|conftest\.py$)")
ENOUGH_WORDS = 4  # shorter lines can be the same by chance


@dataclass(frozen=True)
class Checked:
    case: Case
    problems: tuple[str, ...]
    tests: int = 0  # hidden tests that fail on the change and pass before it
    log: str = ""  # the end of a run that went wrong, untrusted


async def check_cases(
    cases: Sequence[Case], builder: Builder, folder: Path, *, timeout_seconds: int
) -> AsyncGenerator[Checked]:
    """Each case as soon as it is done, a few at a time."""
    if any(case.has_bug for case in cases):
        try:
            await ready_image()  # once, before anything is fetched
        except DockerProblem as problem:
            raise CaseError(f"the hidden tests can't run: {problem}\n{problem.log}") from problem
    room = asyncio.Semaphore(CASES_AT_ONCE)

    async def check(case: Case) -> Checked:
        async with room:
            try:
                return await _check(case, builder, folder / case.name, timeout_seconds)
            except (CaseError, GitError, RulesError, OSError) as error:
                return Checked(case, (str(error).removeprefix(f"{case.name}: "),))

    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(check(case)) for case in cases]
        for task in asyncio.as_completed(tasks):
            yield await task


async def _check(case: Case, builder: Builder, folder: Path, seconds: int) -> Checked:
    built = await builder.build(case, folder / "repo")
    change = await built.repo.change(built.base, built.head)
    problems = [
        *await problems_with_place(case, built, change),
        *(await leaks(case, built, change) if case.about.kind is Kind.REAL_BUG else ()),
    ]
    if not case.has_bug:
        return Checked(case, tuple(problems))
    before, after = await _run_hidden_tests(case, built, folder / "sandbox", seconds)
    wrong = problems_with_tests(before, after)
    log = (before if set(before.tests.values()) != {Outcome.PASSED} else after).log
    return Checked(case, (*problems, *wrong), len(after.tests), log if wrong else "")


async def _run_hidden_tests(
    case: Case, built: Built, workspace: Path, seconds: int
) -> tuple[OwnTests, OwnTests]:
    """On the code before the change, and on the change."""
    base = await add_files(built.repo, built.base, case.hidden_tests)
    head = await add_files(built.repo, built.head, case.hidden_tests)
    code = GitCodeReader(built.repo, {"base": base, "head": head})
    change = await built.repo.change(base, head)
    target = Target(built.repo, base, head, change, await read_rules(code), code, workspace)
    paths = [path for path in case.hidden_tests if PurePosixPath(path).match("test_*.py")]
    if not paths:
        raise CaseError(f"{case.name}: none of its hidden files is called test_*.py")
    async with DockerSandbox.open(target, timeout_seconds=seconds, runs=1) as sandbox:
        before, after = await asyncio.gather(
            sandbox.run_own_tests("base", paths), sandbox.run_own_tests("head", paths)
        )
    return before, after


def problems_with_tests(before: OwnTests, after: OwnTests) -> list[str]:
    """Every hidden test has to tell the two versions apart, and not by breaking."""
    sides = {
        "before the change": (before, Outcome.PASSED),
        "on the change": (after, Outcome.FAILED),
    }
    problems = [
        f"{name} didn't run in both versions" for name in sorted(before.tests.keys() ^ after.tests)
    ]
    for where, (ran, wanted) in sides.items():
        if ran.problem is not None:
            problems.append(f"the hidden tests gave no result {where}: {ran.problem}")
        elif not ran.tests:
            problems.append(f"no hidden test ran {where}")
        problems += [
            f"{name} has {outcome} {where}"
            for name, outcome in ran.tests.items()
            if outcome is not wanted
        ]
    return problems


async def problems_with_place(case: Case, built: Built, change: Change) -> list[str]:
    """Whether the files and functions that the case names are there, and the bug's in the diff."""
    expected, others = case.about.expected, case.about.other_bugs
    named = [(other.path, other.symbol) for other in others]
    problems = []
    if expected is not None:
        named += [(expected.path, symbol) for symbol in (expected.symbol, *expected.also_at)]
        if expected.path not in {file.path for file in change.reviewed}:
            problems.append(f"{expected.path} isn't in the change")
    code = GitCodeReader(built.repo, {"base": built.base, "head": built.head})
    for path, symbol in named:
        lines = await code.read_lines("head", path)
        if lines is None:
            problems.append(f"there is no {path} on the change")
        elif symbol is not None:
            tree = parse(lines)
            if tree is None or find_symbol(tree, symbol, only_in_functions=False) is None:
                problems.append(f"{path} has no {symbol} on the change")
    return problems


async def leaks(case: Case, built: Built, change: Change) -> list[str]:
    """Words of the fix that got into the case: from its tests, documents, message or comments.

    What the code before the fix says already can't be found this way. Reading it is the only way,
    and ``leaves_out`` is for that.
    """
    problems = [
        f"{file.path} is a test or a document, and a fix's are left out"
        for file in change.files
        if is_test(file.path) or is_document(file.path)
    ]
    source, commit = built.source, case.about.commit
    fix = await source.change(built.parent, commit)
    there = GitCodeReader(source, {"base": built.parent, "head": commit})
    message = (await source.run("show", "--no-patch", "--format=%B", commit)).decode()
    telling, code = {_words(line) for line in message.splitlines()}, set[str]()
    for file in fix.files:
        if file.is_deleted or file.path.endswith(".lock"):
            continue
        lines = await there.read_lines("head", file.path) or ()
        old = await there.read_lines("base", file.old_path) or () if file.old_path else ()
        added = {_words(lines[number - 1]) for number in file.added if number <= len(lines)}
        if is_test(file.path) or is_document(file.path):
            telling |= added
        else:
            comments = added & (said_in(file.path, lines) - said_in(file.path, old))
            telling |= comments
            code |= added - comments
    telling = {line for line in telling - code if len(line.split()) >= ENOUGH_WORDS}

    ours = GitCodeReader(built.repo, {"base": built.base, "head": built.head})
    shown = {_words(line) for line in (case.about.title, *case.about.description.splitlines())}
    for file in change.files:
        before = await ours.read_lines("base", file.old_path) or () if file.old_path else ()
        after = await ours.read_lines("head", file.path) or ()
        problems += [
            f"{file.path} has a comment that only the code before the change has: {line}"
            for line in sorted(said_in(file.path, before) - said_in(file.path, after))
        ]
        shown |= {_words(before[number - 1]) for number in file.removed}
    return [*problems, *(f"it repeats the fix: {line}" for line in sorted(shown & telling))]


def is_test(path: str) -> bool:
    return TEST_FILE.search(path) is not None


def is_document(path: str) -> bool:
    return PurePosixPath(path).suffix in DOCUMENTS


def said_in(path: str, lines: Sequence[str]) -> set[str]:
    """The comments and docstrings of a Python file, line by line."""
    text = "\n".join(lines)
    tree = parse(lines) if path.endswith(".py") else None
    if tree is None:
        return set()
    said = [
        token.string
        for token in tokenize.generate_tokens(io.StringIO(text + "\n").readline)
        if token.type == tokenize.COMMENT
    ]
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            said += (ast.get_docstring(node) or "").splitlines()
    return {words for line in said if (words := _words(line))}


def _words(line: str) -> str:
    """A line without its indent, its comment sign and the spaces in between."""
    return " ".join(line.strip().strip("#\"'").split())


def summary(checked: Sequence[Checked]) -> Mapping[Kind, tuple[int, int]]:
    """For each kind, how many cases can be used and how many there are."""
    return {
        kind: (
            sum(not each.problems for each in checked if each.case.about.kind is kind),
            sum(each.case.about.kind is kind for each in checked),
        )
        for kind in Kind
    }

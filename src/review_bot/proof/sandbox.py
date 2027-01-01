"""Run a generated test on the pull request and on the code before it, and say what that shows.

It can also run a project's own tests, in place. The test set is checked that way.

The code under test decides what it prints and what it writes in its result file, so this module
trusts neither. At worst, a pull request can talk its own test down. It can't get at this machine.
"""

import asyncio
import os
import secrets
from collections.abc import AsyncGenerator, Callable, Coroutine, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from stat import S_ISREG
from typing import Any, Literal

from pydantic import ValidationError, field_validator

from review_bot.models import (
    Finding,
    Model,
    Outcome,
    Proof,
    ProofResult,
    ProofTest,
    Ref,
    Run,
)
from review_bot.policy import classify, fails_as_claimed
from review_bot.ports import Target
from review_bot.proof import docker, trees
from review_bot.proof.check_test import problem_with
from review_bot.proof.cited_code import Watched, cited_code, find_symbol, parse, whole_file
from review_bot.proof.docker import DockerProblem, Ended, Mount
from review_bot.proof.projects import Project, find_project

PLUGIN = Path(__file__).with_name("proof_plugin.py")
OWN_TESTS_PLUGIN = Path(__file__).with_name("own_tests_plugin.py")
TEST_FILE = "test_generated.py"
RESULT_FILE = "result.json"
MAX_RESULT_BYTES = 1_000_000
MAX_FILE_BYTES = 10_485_760
INSTALL_SECONDS = 600
CONTAINERS_AT_ONCE = 4
NOBODY = 65534
PYTHON = "/env/venv/bin/python"
TOO_OLD = 3  # the exit code of the last line of both scripts below

# Fixed text, run inside the container. Nothing from the reviewed repo is pasted into it.
_PYTEST = f"uv pip install --python {PYTHON} pytest==9.2.0"
_CHECK_PYTHON = (
    f"{PYTHON} -P -c 'import sys; sys.exit(sys.version_info < (3, 12))' || exit {TOO_OLD}"
)
INSTALL_PROJECT = (
    f"set -e; uv sync --locked; {PYTHON} -P -c 'import pytest' 2>/dev/null || {_PYTEST}; "
    f"{_CHECK_PYTHON}"
)
INSTALL_PYTEST_ONLY = f"set -e; uv venv --no-project /env/venv; {_PYTEST}; {_CHECK_PYTHON}"


class ResultProblem(Exception):
    """The container left no result that can be used. The message goes in the report."""


class ReportedRun(Model):
    """What the plugin writes, or what the code under test wrote in its place."""

    outcome: Literal[Outcome.PASSED, Outcome.FAILED, Outcome.BROKEN]
    exception: str | None
    reached_cited_line: bool

    @field_validator("exception")
    @classmethod
    def _is_a_class_name(cls, name: str | None) -> str | None:
        if name is not None and not (name.isidentifier() and len(name) <= 100):
            raise ValueError("isn't the name of an exception")
        return name


class ReportedTests(Model):
    """What the plugin for a project's own tests writes, by the name pytest gives each test."""

    tests: dict[str, Literal[Outcome.PASSED, Outcome.FAILED, Outcome.BROKEN]]


@dataclass(frozen=True)
class OwnTests:
    """How a project's own tests ended. A skipped one counts as broken: it shows nothing."""

    tests: dict[str, Outcome]
    log: str  # untrusted, like the names of the tests
    problem: str | None = None  # why there is no result


@dataclass(frozen=True)
class Attempt:
    run: Run
    log: str
    problem: str | None = None  # why there is no result, when it wasn't pytest that said so


@dataclass(frozen=True)
class Installed:
    """One project of one version, ready to run tests."""

    project: Project
    code: Path
    environment: Path


@dataclass
class _Once:
    """Does a job the first time it's asked for. Later callers get the same answer or error."""

    tasks: dict[object, asyncio.Task[Any]] = field(default_factory=dict)

    async def get[T](self, key: object, job: Callable[[], Coroutine[Any, Any, T]]) -> T:
        if key not in self.tasks:
            self.tasks[key] = asyncio.create_task(job())
        # Shielded: one caller that gives up mustn't stop the job for the others.
        return await asyncio.shield(self.tasks[key])

    async def stop(self) -> None:
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)


@dataclass
class DockerSandbox:
    """Proves findings of one review. Both versions are exported and installed once."""

    target: Target
    timeout_seconds: int
    runs: int
    _once: _Once = field(default_factory=_Once)
    _room: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(CONTAINERS_AT_ONCE))

    @classmethod
    @asynccontextmanager
    async def open(
        cls, target: Target, *, timeout_seconds: int, runs: int
    ) -> AsyncGenerator["DockerSandbox"]:
        """Everything it writes is in the workspace, which is gone when this ends."""
        await trees.remove(target.workspace)  # a killed run may have left one
        await asyncio.to_thread(target.workspace.mkdir, mode=0o700)
        sandbox = cls(target, timeout_seconds, runs)
        try:
            yield sandbox
        finally:
            await sandbox._once.stop()
            await trees.remove(target.workspace)

    async def prove(self, finding: Finding, test: ProofTest) -> ProofResult:
        if not finding.path.endswith(".py"):
            return _unproven("only Python code can be tested, and this isn't a .py file")
        if problem := problem_with(test, finding):
            return _unproven(problem, needs_repair=True)
        try:
            return await self._prove(finding, test)
        except DockerProblem as problem:
            return _unproven(str(problem), log=problem.log)

    async def _prove(self, finding: Finding, test: ProofTest) -> ProofResult:
        lines = await self.target.code.read_lines("head", finding.path)
        cited = cited_code(None if lines is None else parse(lines), finding.line)
        attempts = (
            self._attempt("head", finding.path, cited.watched, test) for _ in range(self.runs)
        )
        on_pr: list[Attempt] = []
        for ended in await asyncio.gather(*attempts, return_exceptions=True):
            if isinstance(ended, BaseException):
                raise ended  # only now, when none of the others is still running
            on_pr.append(ended)
        before: Attempt | None = None
        if all(fails_as_claimed(test, attempt.run) for attempt in on_pr):
            before = await self._before(finding.path, cited.symbol, cited.watched, test)
        runs = tuple(attempt.run for attempt in on_pr)
        proof = classify(test, runs, None if before is None else before.run)
        return ProofResult(
            proof=proof,
            reason=_reason(proof, test, on_pr, before),
            on_pr=runs,
            at_merge_base=None if before is None else before.run,
            needs_repair=proof is not Proof.FLAKY and _is_at_fault(test, runs),
            log_tail=next(
                (each.log for each in on_pr if not fails_as_claimed(test, each.run)), on_pr[0].log
            ),
        )

    async def _before(
        self, path: str, symbol: str | None, on_pr: Watched, test: ProofTest
    ) -> Attempt:
        """The same test on the merge base, or "absent" if the code it is about is new."""
        old_path = self.target.change.old_path(path)
        if old_path is None or not await self.target.code.exists("base", old_path):
            return Attempt(Run(outcome=Outcome.ABSENT), "")
        lines = await self.target.code.read_lines("base", old_path) or ()
        tree = parse(lines)
        if tree is None or symbol is None:
            return await self._attempt("base", old_path, whole_file(len(lines)), test)
        watched = find_symbol(tree, symbol, only_in_functions=on_pr.only_in_functions)
        if watched is not None:
            return await self._attempt("base", old_path, watched, test)
        # A new method can take the place of an inherited one. If the test passes without it,
        # the change did break something.
        with suppress(DockerProblem):
            before = await self._attempt("base", old_path, whole_file(len(lines)), test)
            if before.run.outcome is Outcome.PASSED:
                return before
        return Attempt(Run(outcome=Outcome.ABSENT), "")

    async def _attempt(self, ref: Ref, path: str, watched: Watched, test: ProofTest) -> Attempt:
        """Run the test once. The container can write to one file, which is made for it here."""
        image = await self._once.get("image", docker.ready_image)
        installed = await self._installed(image, ref, path)
        lines = ",".join(f"{first}-{last}" for first, last in watched.lines)
        ended, result = await self._run(
            image,
            installed,
            PLUGIN,
            {TEST_FILE: test.code},
            [
                *("-p", "proof_plugin", "--import-mode=importlib"),
                *("-c", "/dev/null", "--rootdir", f"/work/{installed.project.folder}"),
                *("--cited", f"/work/{path}:{lines}"),
                *(["--cited-only-in-functions"] if watched.only_in_functions else []),
                *("--proof-out", f"/out/{RESULT_FILE}", f"/proof/{TEST_FILE}"),
            ],
        )
        return await asyncio.to_thread(_read_attempt, ended, result, self.timeout_seconds)

    async def run_own_tests(self, ref: Ref, paths: Sequence[str]) -> OwnTests:
        """Run test files that are in this version, as the project would.

        Unlike a generated test they get the project's conftest.py and pytest settings. So this is
        for code that somebody has read, and the container is just as locked. All the files have to
        belong to one project.
        """
        try:
            image = await self._once.get("image", docker.ready_image)
            installed = await self._installed(image, ref, paths[0])
            ended, result = await self._run(
                image,
                installed,
                OWN_TESTS_PLUGIN,
                {},
                [
                    *("-p", OWN_TESTS_PLUGIN.stem, "--own-tests-out", f"/out/{RESULT_FILE}"),
                    *(f"/work/{path}" for path in paths),
                ],
            )
            found = await asyncio.to_thread(
                _read_as, ReportedTests, ended, result, self.timeout_seconds
            )
        except DockerProblem as problem:
            return OwnTests({}, problem.log, str(problem))
        except ResultProblem as problem:
            return OwnTests({}, ended.log, str(problem))
        return OwnTests(dict(found.tests), ended.log)

    async def _run(
        self,
        image: str,
        installed: Installed,
        plugin: Path,
        files: Mapping[str, str],
        arguments: Sequence[str],
    ) -> tuple[Ended, Path]:
        """One run of pytest, without a network. Also where the plugin was told to write."""
        project = installed.project
        folder = self.target.workspace / f"run-{secrets.token_hex(8)}"
        result = folder / "out" / RESULT_FILE
        await asyncio.to_thread(_lay_out, folder, plugin, files, result)
        work = f"/work/{project.folder}"
        search = ["/proof", work, *(f"/work/{each}" for each in project.import_paths)]
        async with self._room:
            ended = await docker.run(
                image,
                [
                    *(PYTHON, "-P", "-m", "pytest", "--color=no", "-p", "no:cacheprovider"),
                    *arguments,
                ],
                options=("--network", "none", "--ulimit", f"fsize={MAX_FILE_BYTES}"),
                variables={
                    "HOME": "/tmp",
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": ":".join(search),
                },
                mounts=(
                    Mount(installed.code, "/work"),
                    Mount(installed.environment, "/env"),
                    Mount(folder / "proof", "/proof"),
                    # The file alone, so nothing can put a link in its place or fill the disk.
                    Mount(result, f"/out/{RESULT_FILE}", is_writable=True),
                ),
                user=_user(),
                folder=work,
                seconds=self.timeout_seconds,
            )
        return ended, result

    async def _installed(self, image: str, ref: Ref, path: str) -> Installed:
        project = await find_project(self.target.code, ref, path, self.target.rules)
        if ":" in project.folder or not project.folder.isprintable():
            raise DockerProblem("the project's folder has a name that Python can't search")

        async def install() -> Installed:
            code = await self._once.get(("code", ref), lambda: self._export(ref))
            return await self._install(image, ref, code, project)

        return await self._once.get(("install", ref, project), install)

    async def _export(self, ref: Ref) -> Path:
        folder = self.target.workspace / ref
        commit = self.target.head if ref == "head" else self.target.merge_base
        await trees.export(self.target.repo, commit, folder)
        await asyncio.to_thread(_hand_over, folder)
        return folder

    async def _install(self, image: str, ref: Ref, code: Path, project: Project) -> Installed:
        """With a network, because packages have to come from somewhere.

        The container holds no secret, but it reaches whatever this machine can reach.
        """
        environment = self.target.workspace / f"env-{ref}-{secrets.token_hex(4)}"
        await asyncio.to_thread(environment.mkdir)
        await asyncio.to_thread(_hand_over, environment)
        async with self._room:
            ended = await docker.run(
                image,
                ["sh", "-c", INSTALL_PROJECT if project.is_installed else INSTALL_PYTEST_ONLY],
                options=(),
                variables={
                    "HOME": "/tmp",
                    "UV_PROJECT_ENVIRONMENT": "/env/venv",
                    "UV_CACHE_DIR": "/env/cache",
                    "UV_PYTHON_INSTALL_DIR": "/env/python",
                    "UV_NO_PROGRESS": "1",
                    "NO_COLOR": "1",
                },
                mounts=(
                    Mount(code, "/work", is_writable=True),
                    Mount(environment, "/env", is_writable=True),
                ),
                user=_user(),
                # Away from the repo when it isn't installed, where its settings for uv don't count.
                folder=f"/work/{project.folder}" if project.is_installed else "/tmp",
                seconds=INSTALL_SECONDS,
            )
        where = "the change" if ref == "head" else "the code before the change"
        if ended.code == TOO_OLD:
            raise DockerProblem("the project runs on a Python older than 3.12", ended.log)
        if ended.is_out_of_time:
            raise DockerProblem(
                f"installing {where} took more than {INSTALL_SECONDS // 60} minutes", ended.log
            )
        if ended.code != 0:
            raise DockerProblem(f"{where} couldn't be installed", ended.log)
        return Installed(project, code, environment)


def _user() -> str:
    """Never root: on a machine where the bot runs as root, the container gets "nobody"."""
    user, group = os.getuid(), os.getgid()
    return f"{NOBODY}:{NOBODY}" if user == 0 else f"{user}:{group}"


def _hand_over(folder: Path) -> None:
    if os.getuid() == 0:
        trees.give(folder, NOBODY, NOBODY)


def _lay_out(folder: Path, plugin: Path, files: Mapping[str, str], result: Path) -> None:
    (folder / "proof").mkdir(parents=True)
    (folder / "proof" / plugin.name).write_bytes(plugin.read_bytes())
    for name, text in files.items():
        (folder / "proof" / name).write_text(text, encoding="utf-8")
    result.parent.mkdir()
    result.touch()
    _hand_over(folder)


def _read_attempt(ended: Ended, result: Path, seconds: int) -> Attempt:
    """One run as it counts. Without a result that can be used, the test is broken."""
    try:
        found = _read_as(ReportedRun, ended, result, seconds)
    except ResultProblem as problem:
        return Attempt(Run(outcome=Outcome.BROKEN), ended.log, str(problem))
    return Attempt(Run(**found.model_dump()), ended.log)


def _read_as[M: Model](kind: type[M], ended: Ended, result: Path, seconds: int) -> M:
    """The result of a run, or why there is none that can be used."""
    if ended.is_out_of_time:
        raise ResultProblem(f"it was still running after {seconds} seconds")
    try:
        return read_result(result, kind)
    except ResultProblem as problem:
        if ended.code == docker.KILLED:
            raise ResultProblem(
                "it was killed, most likely because it ran out of memory"
            ) from problem
        raise


def read_result[M: Model](path: Path, kind: type[M]) -> M:
    """Read a file that untrusted code wrote. No link is followed, and no pipe is waited for."""
    try:
        file = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise ResultProblem("its result file is gone or is a link") from error
    try:
        about = os.fstat(file)
        if not S_ISREG(about.st_mode):
            raise ResultProblem("its result isn't a plain file")
        if about.st_size > MAX_RESULT_BYTES:
            raise ResultProblem("its result file is too big to be real")
        content = os.read(file, MAX_RESULT_BYTES)
    finally:
        os.close(file)
    if not content:
        raise ResultProblem("it ended without leaving a result")
    try:
        return kind.model_validate_json(content)
    except ValidationError as error:
        raise ResultProblem("its result file doesn't hold a result") from error


def _unproven(reason: str, *, log: str = "", needs_repair: bool = False) -> ProofResult:
    return ProofResult(
        proof=Proof.INCONCLUSIVE,
        reason=reason,
        on_pr=(),
        at_merge_base=None,
        needs_repair=needs_repair,
        log_tail=log,
    )


def _is_at_fault(test: ProofTest, on_pr: Sequence[Run]) -> bool:
    """The test broke, raised another error than it named, or never ran the cited code."""
    return any(
        run.outcome is Outcome.BROKEN
        or not run.reached_cited_line
        or (run.outcome is Outcome.FAILED and run.exception != test.expected_exception)
        for run in on_pr
    )


def _reason(
    proof: Proof,
    test: ProofTest,
    on_pr: Sequence[Attempt],
    before: Attempt | None,
) -> str:
    times = len(on_pr)
    failed = f"failed {times} of {times} times on the change"
    if proof is Proof.FLAKY:
        each_time = [each.run.exception or each.run.outcome for each in on_pr]
        return f"ended differently each time: {', '.join(each_time)}"
    if proof is Proof.NOT_SHOWN:
        reached = all(each.run.reached_cited_line for each in on_pr)
        return "passed" if reached else "passed, without running the cited code each time"
    for attempt in on_pr:
        if not fails_as_claimed(test, attempt.run):
            return _what_went_wrong(test, attempt)
    if before is None:  # can't be: then every run failed as claimed
        return failed
    if proof is Proof.REGRESSION:
        return f"{failed} and passed on the code before it"
    if proof is Proof.NEW_CODE:
        return f"{failed}, and the code before it didn't have this yet"
    if proof is Proof.PRE_EXISTING:
        return f"{failed}, and in the same way on the code before it"
    if test.expectation is None and before.run.outcome is not Outcome.BROKEN:
        return f"{failed}, but not only there, and nothing but the model says what is right"
    return f"{failed}. On the code before it, {_what_went_wrong(test, before)}"


def _what_went_wrong(test: ProofTest, attempt: Attempt) -> str:
    run = attempt.run
    if attempt.problem is not None:
        return attempt.problem
    if run.outcome is Outcome.BROKEN:
        return f"it broke before the test itself ran ({run.exception or 'no error given'})"
    if run.exception != test.expected_exception:
        return f"it failed with {run.exception} instead of {test.expected_exception}"
    return (
        "it failed without running the cited code. What runs on import, in a fixture's clean-up or "
        "in another process doesn't count"
    )

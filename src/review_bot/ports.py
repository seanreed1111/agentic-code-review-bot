"""The parts that can be swapped. Today every agent answers from a file."""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from review_bot.models import (
    Finding,
    FindingDraft,
    ProofResult,
    ProofTest,
    Ref,
    RepoRules,
    Verification,
)
from review_bot.repo.diff import Change
from review_bot.repo.git_repo import GitRepo


class StageError(Exception):
    """A stage couldn't do its job. The message is shown in the report."""


class CodeReader(Protocol):
    async def exists(self, ref: Ref, path: str) -> bool:
        """Whether that version has anything at this path, readable or not."""
        ...

    async def read_lines(self, ref: Ref, path: str) -> Sequence[str] | None:
        """The file's lines, or None if there is no such text file in that version."""
        ...


class Finder(Protocol):
    async def find(self, change: Change) -> Sequence[FindingDraft]: ...


class Verifier(Protocol):
    async def verify(self, finding: Finding) -> Verification:
        """Judge the claim and every merged claim. Refuted means that all of them are wrong."""
        ...


class TestWriter(Protocol):
    async def write_test(
        self, finding: Finding, verification: Verification | None
    ) -> ProofTest | None:
        """One test, or None if this finding can't be tested."""
        ...


class Sandbox(Protocol):
    async def prove(self, finding: Finding, test: ProofTest) -> ProofResult:
        """Run the test. If it can't be run, the answer is inconclusive and says why."""
        ...


@dataclass(frozen=True)
class Target:
    """The two versions that a sandbox runs tests on."""

    repo: GitRepo
    merge_base: str
    head: str
    change: Change
    rules: RepoRules
    code: CodeReader
    workspace: Path  # a folder that the sandbox may make, and has to delete


type OpenSandbox = Callable[[Target], AbstractAsyncContextManager[Sandbox]]

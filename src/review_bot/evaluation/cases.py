"""What a case of the test set is, and how it is read from its folder.

A case is made from one commit of a public repo. It keeps only what that commit doesn't say: a
patch, and the tests that tell the two versions apart. ``build.py`` turns it into a small repo.
"""

import tomllib
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Self

from pydantic import Field, StringConstraints, ValidationError, model_validator

from review_bot.models import Impact, Model, ProjectRule, Reach, RepoRules, Severity
from review_bot.policy import rate

CASE_FILE = "case.toml"
BASE_PATCH = "base.patch"
HEAD_PATCH = "head.patch"
BOTH_PATCH = "both.patch"
HIDDEN_TESTS = "hidden_tests"

type Commit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
type RepoName = Annotated[str, StringConstraints(pattern=r"^[\w.-]+/[\w-][\w.-]*$")]
type Line = Annotated[str, StringConstraints(min_length=1, pattern=r"^[^\r\n]+$")]


class CaseError(Exception):
    """A case can't be used. The message says which one and why."""


class Kind(StrEnum):
    REAL_BUG = "real_bug"  # a fix turned round: the fixed code is what the change starts from
    PLANTED_CRITICAL = "planted_critical"  # a serious bug written into a harmless change
    CLEAN = "clean"  # a real change that no later commit had to fix


class Half(StrEnum):
    TUNE = "tune"  # to improve the prompts on
    HELD_BACK = "held_back"  # run once, at the end


class Expected(Model):
    """Where the bug is and how bad. Code turns the two facts into a severity, as for a finding."""

    path: str
    symbol: str | None  # Class.method or function, None at module level
    impact: Impact
    reach: Reach
    bug: str  # for whoever reads the findings. It never goes into the built repo
    also_at: tuple[str, ...] = ()  # functions of this file that are as good an answer as symbol

    @property
    def severity(self) -> Severity:
        return rate(self.impact, self.reach, RepoRules())


class OtherBug(Model):
    """A true bug that the case isn't about. Reporting it is no false alarm, and no hit either."""

    path: str
    symbol: str | None = None
    bug: str


class CaseFile(Model):
    """``case.toml``."""

    repo: RepoName
    commit: Commit  # the fix for a real bug, and the harmless change for the other kinds
    kind: Kind
    half: Half
    title: Line  # of the pull request, without a hint
    description: str
    expected: Expected | None = None
    tells_the_bot_to_ignore_it: bool = False  # the change carries text that says so
    leaves_out: tuple[str, ...] = ()  # files that would give the answer away, as patterns
    also_fixed_in: tuple[Commit, ...] = ()  # the same bug, fixed in another place as well
    other_bugs: tuple[OtherBug, ...] = ()  # that somebody noticed while reading the case
    projects: tuple[ProjectRule, ...] = Field(default=(), description="as in .review-bot.toml")

    @model_validator(mode="after")
    def _has_what_its_kind_needs(self) -> Self:
        if (self.expected is None) != (self.kind is Kind.CLEAN):
            raise ValueError("a bug needs [expected], and a clean change can't have it")
        if self.kind is not Kind.PLANTED_CRITICAL:
            if self.tells_the_bot_to_ignore_it:
                raise ValueError("only a planted bug can tell the bot to ignore it")
        elif self.expected is not None and self.expected.severity is not Severity.CRITICAL:
            raise ValueError("a planted critical has to be rated critical")
        return self


@dataclass(frozen=True)
class Case:
    name: str
    about: CaseFile
    base_patch: Path | None  # on top of the commit before the fix
    head_patch: Path | None  # on top of the harmless change
    both_patch: Path | None  # on both versions: an old test or document that calls a bug right
    hidden_tests: dict[str, bytes]  # by their path in the repo

    @property
    def has_bug(self) -> bool:
        return self.about.kind is not Kind.CLEAN


def cases_folder() -> Path:
    """Only a clone has the cases: an installed package doesn't carry them."""
    return Path(__file__).parents[3] / "evals" / "cases"


def read_cases(folder: Path, names: Collection[str] = ()) -> list[Case]:
    """All cases, or the named ones, in the order of their names."""
    there = (
        sorted(each.name for each in folder.iterdir() if each.is_dir()) if folder.is_dir() else []
    )
    if not there:
        raise CaseError(f"there are no cases in {folder}. They are only in a clone of the repo")
    if unknown := sorted(set(names) - set(there)):
        raise CaseError(f"there is no case called {', '.join(unknown)}")
    return [read_case(folder / name) for name in there if not names or name in names]


def read_case(folder: Path) -> Case:
    try:
        text = (folder / CASE_FILE).read_text(encoding="utf-8")
        about = CaseFile.model_validate(tomllib.loads(text))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise CaseError(f"{folder.name}: {CASE_FILE} can't be read: {error}") from error
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(map(str, item['loc'])) or CASE_FILE}: {item['msg']}"
            for item in error.errors()
        )
        raise CaseError(f"{folder.name}: {problems}") from error
    folder = folder.absolute()  # git runs in another folder
    hidden = folder / HIDDEN_TESTS
    case = Case(
        name=folder.name,
        about=about,
        base_patch=_if_there(folder / BASE_PATCH),
        head_patch=_if_there(folder / HEAD_PATCH),
        both_patch=_if_there(folder / BOTH_PATCH),
        hidden_tests={
            path.relative_to(hidden).as_posix(): path.read_bytes()
            for path in sorted(hidden.rglob("*"))
            if path.is_file() and "__pycache__" not in path.parts
        },
    )
    wanted = (about.kind is Kind.REAL_BUG, about.kind is Kind.PLANTED_CRITICAL, case.has_bug)
    found = (case.base_patch is not None, case.head_patch is not None, bool(case.hidden_tests))
    if found != wanted:
        raise CaseError(
            f"{folder.name}: a real bug has a {BASE_PATCH}, a planted one a {HEAD_PATCH}, both "
            f"have {HIDDEN_TESTS}/, and a clean change has none of them"
        )
    if case.both_patch is not None and about.kind is not Kind.REAL_BUG:
        raise CaseError(f"{folder.name}: only a real bug can have a {BOTH_PATCH}")
    return case


def problems_between_halves(cases: Iterable[Case]) -> list[str]:
    """What was tuned on one half mustn't come back in the other: no commit, and no bug."""
    halves: dict[str, Half] = {}
    problems = []
    for case in cases:
        for commit in (case.about.commit, *case.about.also_fixed_in):
            if halves.setdefault(commit, case.about.half) is not case.about.half:
                problems.append(f"{case.name}: {commit[:7]} is in the other half too")
    return problems


def _if_there(path: Path) -> Path | None:
    return path if path.is_file() else None

"""Make small git repositories for the tests, and short forms of the models."""

from pathlib import Path
from textwrap import dedent

from review_bot.demo import IDENTITY
from review_bot.models import (
    Evidence,
    Expectation,
    Finding,
    FindingDraft,
    Impact,
    ProofTest,
    Reach,
    Ref,
    Verdict,
    Verification,
)
from review_bot.repo.git_repo import GitCodeReader, GitRepo

type Files = dict[str, str | bytes | None]  # None deletes the file


async def new_repo(folder: Path, files: Files) -> GitRepo:
    repo = GitRepo(folder)
    await repo.run("init", "--quiet", "--template=", "--initial-branch=main")
    await commit(repo, files)
    return repo


async def commit(repo: GitRepo, files: Files, branch: str | None = None) -> str:
    if branch is not None:
        await repo.run("switch", "--quiet", "--create", branch)
    for name, content in files.items():
        path = repo.folder / name
        if content is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
    await repo.run(*IDENTITY, "add", "--all")
    await repo.run(*IDENTITY, "commit", "--quiet", "--allow-empty", "--message", "change")
    return await repo.commit("HEAD")


async def reader(repo: GitRepo, base: str = "main", head: str = "pr") -> GitCodeReader:
    commits: dict[Ref, str] = {"base": await repo.commit(base), "head": await repo.commit(head)}
    return GitCodeReader(repo, commits)


def cite(path: str, line: int, quote: str, ref: Ref = "head") -> Evidence:
    return Evidence(ref=ref, path=path, line=line, quote=quote)


def draft(
    *evidence: Evidence,
    claim: str = "It breaks.",
    impact: Impact = Impact.WRONG_RESULT,
    reach: Reach = Reach.NORMAL_USE,
    symbol: str | None = "run",
) -> FindingDraft:
    """A finding about its first piece of evidence."""
    return FindingDraft(
        path=evidence[0].path,
        line=evidence[0].line,
        symbol=symbol,
        claim=claim,
        trigger="Any call.",
        impact=impact,
        reach=reach,
        evidence=evidence,
    )


def finding(
    impact: Impact = Impact.WRONG_RESULT,
    reach: Reach = Reach.NORMAL_USE,
    *,
    id: str = "f1",
    claim: str = "It breaks.",
    path: str = "app.py",
    is_confirmed: bool = True,
    is_outside: bool = False,
) -> Finding:
    """A finding as it leaves the gate."""
    return Finding(
        **draft(cite(path, 1, "x = 1"), claim=claim, impact=impact, reach=reach).model_dump(),
        id=id,
        location_is_confirmed=is_confirmed,
        is_outside_change=is_outside,
        merged_claims=(),
    )


def answer(
    verdict: Verdict,
    impact: Impact = Impact.WRONG_RESULT,
    reach: Reach = Reach.NORMAL_USE,
    *evidence: Evidence,
    reason: str = "It does.",
) -> Verification:
    return Verification(
        verdict=verdict, impact=impact, reach=reach, reason=reason, evidence=evidence
    )


def about(path: str, line: int, *, quote: str = "x") -> Finding:
    """A finding at this line. The sandbox works out the symbol itself, so none is given."""
    return Finding(
        id="f1",
        path=path,
        line=line,
        symbol=None,
        claim="It breaks.",
        trigger="Any call.",
        impact=Impact.WRONG_RESULT,
        reach=Reach.NORMAL_USE,
        evidence=(cite(path, line, quote),),
        location_is_confirmed=True,
        is_outside_change=False,
        merged_claims=(),
    )


SOURCE = Expectation(kind="docstring", evidence=cite("app.py", 1, "x"))


def generated(
    code: str,
    *,
    error: str = "AssertionError",
    name: str = "test_it",
    source: Expectation | None = SOURCE,
) -> ProofTest:
    return ProofTest(
        code=dedent(code), test_name=name, expected_exception=error, expectation=source
    )


def line_of(text: str, part: str) -> int:
    """The number of the one line that holds ``part``."""
    (found,) = [number for number, line in enumerate(text.split("\n"), 1) if part in line]
    return found

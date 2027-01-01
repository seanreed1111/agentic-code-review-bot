"""Turn a case into a small git repo with two branches, as a pull request would leave it.

Everything happens on git objects. The repo of the case gets only the two versions: never the
fix, its message or its tests, which would give the answer away.
"""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from review_bot.demo import IDENTITY
from review_bot.evaluation.cases import Case, CaseError, Kind
from review_bot.repo.git_repo import GitError, GitRepo
from review_bot.repo.rules import RULES_FILE

MAIN, CHANGE = "main", "change"
BEFORE = "The code before the change"
DATE = "2026-12-28T12:00:00Z"  # fixed, so the same case always gives the same commits
GITHUB = "https://github.com/"
# Never in a case: the source repos track their bugs in .beads, and the others can start commands
# when somebody opens the built repo in a coding agent.
NEVER = (
    *("*.beads/*", ".claude/*", "*/.claude/*", ".cursor/*", "*/.cursor/*"),
    ".mcp.json",
)
# None of this user's settings: a git filter could run on files of the case.
NO_SETTINGS = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}
NO_QUESTIONS = {"GIT_TERMINAL_PROMPT": "0"}


@dataclass(frozen=True)
class Built:
    repo: GitRepo
    base: str
    head: str
    source: GitRepo  # holds the original commits too
    parent: str  # the original commit's parent


@dataclass
class Builder:
    """Builds cases, and fetches each source commit once."""

    scratch: Path  # for the source repos. The caller deletes it
    sources: str = GITHUB
    _locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    _fetched: dict[str, set[str]] = field(default_factory=dict)  # for each source repo

    async def build(self, case: Case, folder: Path) -> Built:
        """Make the case's repo in this new folder, with the change checked out."""
        try:
            return await self._build(case, folder)
        except GitError as error:
            raise CaseError(f"{case.name}: {error}") from error

    async def _build(self, case: Case, folder: Path) -> Built:
        source, commit = await self._fetch(case), case.about.commit
        parent = await source.commit(f"{commit}^")
        before = await self._version(case, source, parent, case.both_patch, case.base_patch)
        after = (
            await self._version(case, source, parent, case.both_patch)
            if case.about.kind is Kind.REAL_BUG
            else await self._version(case, source, commit, case.head_patch)
        )
        if before == after:
            raise CaseError(f"{case.name}: both versions are the same")
        base = await _commit(source, before, BEFORE)
        message = f"{case.about.title}\n\n{case.about.description.strip()}\n"
        head = await _commit(source, after, message, base)

        await asyncio.to_thread(folder.mkdir, parents=True)
        repo = await _new_repo(folder)
        refs = {MAIN: base, CHANGE: head}
        for branch, each in refs.items():
            await source.run("update-ref", f"refs/cases/{case.name}/{branch}", each)
        await repo.run(
            *("fetch", "--quiet", "--no-tags", "--no-write-fetch-head"),
            *("--update-head-ok", str(source.folder)),
            *(f"refs/cases/{case.name}/{branch}:refs/heads/{branch}" for branch in refs),
            variables=NO_SETTINGS,
        )
        await repo.run(*IDENTITY, "switch", "--quiet", CHANGE, variables=NO_SETTINGS)
        return Built(repo, base, head, source, parent)

    async def _fetch(self, case: Case) -> GitRepo:
        """The commit and its parent, and nothing else of the repo."""
        name, commit = case.about.repo, case.about.commit
        folder = self.scratch / name.replace("/", "--")
        async with self._locks.setdefault(name, asyncio.Lock()):
            if not folder.exists():
                await asyncio.to_thread(folder.mkdir, parents=True)
                await _new_repo(folder)
            source = GitRepo(folder)
            fetched = self._fetched.setdefault(name, set())
            if commit not in fetched:
                # All of them again: --depth=2 alone would cut off the parent of an earlier one
                # that happens to be this one's parent. What is there already isn't sent again.
                await source.run(
                    *("-c", "gc.auto=0", "fetch", "--quiet", "--no-tags", "--depth=2"),
                    *("--end-of-options", f"{self.sources}{name}", *sorted(fetched), commit),
                    variables=NO_QUESTIONS,
                )
                fetched.add(commit)
        return source

    async def _version(self, case: Case, source: GitRepo, start: str, *patches: Path | None) -> str:
        """The tree of one version: a commit, its patches, and without what is left out of both."""
        index = {"GIT_INDEX_FILE": str(source.folder / f"index-{case.name}")}
        await source.run("read-tree", start, variables=index)
        for patch in patches:
            if patch is not None:
                await source.run(
                    *("apply", "--cached", "--whitespace=nowarn", str(patch)), variables=index
                )
        paths = await source.files(await source.commit(start))
        left_out = set[str]()
        for pattern in (*NEVER, *case.about.leaves_out):
            found = {path for path in paths if fnmatchcase(path, pattern)}
            if not found and pattern not in NEVER:
                raise CaseError(f"{case.name}: nothing matches {pattern!r} in leaves_out")
            left_out |= found
        if left_out:
            await source.run(
                *("--literal-pathspecs", "rm", "--cached", "--force", "--quiet", "--"),
                *sorted(left_out),
                variables=index,
            )
        if case.about.projects:
            await _add(source, index, {RULES_FILE: _rules(case).encode()})
        return (await source.run("write-tree", variables=index)).decode().strip()


async def add_files(repo: GitRepo, commit: str, files: Mapping[str, bytes]) -> str:
    """A commit with these files on top, on no branch."""
    index = {"GIT_INDEX_FILE": str(repo.folder / ".git" / f"index-{commit}")}
    await repo.run("read-tree", commit, variables=index)
    await _add(repo, index, files)
    tree = (await repo.run("write-tree", variables=index)).decode().strip()
    return await _commit(repo, tree, "With the hidden tests", commit)


async def _add(repo: GitRepo, index: Mapping[str, str], files: Mapping[str, bytes]) -> None:
    waiting = repo.folder / ".git" / f"{Path(index['GIT_INDEX_FILE']).name}-file"
    for path, content in files.items():
        await asyncio.to_thread(waiting.write_bytes, content)
        blob = (await repo.run("hash-object", "-w", "--no-filters", str(waiting))).decode().strip()
        await repo.run(
            *("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}"), variables=index
        )


async def _new_repo(folder: Path) -> GitRepo:
    repo = GitRepo(folder)
    await repo.run(
        *IDENTITY,
        *("init", "--quiet", "--template=", "--object-format=sha1", f"--initial-branch={MAIN}"),
    )
    return repo


async def _commit(repo: GitRepo, tree: str, message: str, parent: str | None = None) -> str:
    out = await repo.run(
        *IDENTITY,
        *("commit-tree", *(() if parent is None else ("-p", parent)), "-m", message, tree),
        dates=DATE,
    )
    return out.decode().strip()


def _rules(case: Case) -> str:
    """A ``.review-bot.toml``, for code that no pyproject.toml covers. JSON strings are TOML too."""
    return "".join(
        f"[[projects]]\npath = {json.dumps(rule.path)}\n"
        f"import_paths = {json.dumps(list(rule.import_paths))}\n"
        for rule in case.about.projects
    )

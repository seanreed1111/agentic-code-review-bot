"""Short ways to prove something about a small repository in a real container."""

from contextlib import AbstractAsyncContextManager
from pathlib import Path

from review_bot.models import RepoRules
from review_bot.ports import Target
from review_bot.proof.sandbox import DockerSandbox
from review_bot.repo.git_repo import GitRepo
from tests.repos import Files, commit, new_repo, reader


async def target(repo: GitRepo, workspace: Path, rules: RepoRules | None = None) -> Target:
    """The branches ``main`` and ``pr`` as the two versions."""
    base, head = await repo.commit("main"), await repo.commit("pr")
    return Target(
        repo=repo,
        merge_base=base,
        head=head,
        change=await repo.change(base, head),
        rules=rules or RepoRules(),
        code=await reader(repo),
        workspace=workspace,
    )


async def two_versions(folder: Path, before: Files, after: Files) -> GitRepo:
    (folder / "repo").mkdir(parents=True)
    repo = await new_repo(folder / "repo", before)
    await commit(repo, after, branch="pr")
    return repo


def sandbox(
    target: Target, *, seconds: int = 30, runs: int = 3
) -> AbstractAsyncContextManager[DockerSandbox]:
    return DockerSandbox.open(target, timeout_seconds=seconds, runs=runs)

"""``review-bot demo``: one whole review of a tiny made-up pull request, free and offline.

The recipe is examples/pages/: the files before the change, the files after it, and the findings.
"""

import shutil
from pathlib import Path

from review_bot.models import Lane, Review
from review_bot.policy import WORST_FIRST
from review_bot.repo.git_repo import GitRepo

BASE, HEAD = "main", "faster-pages"
FINDINGS = "findings.json"
# Fixed names and dates, and none of the user's own git settings, so the commit ids never change.
IDENTITY = (
    *("-c", "user.name=Demo", "-c", "user.email=demo@example.invalid"),
    *("-c", "commit.gpgSign=false", "-c", "core.hooksPath=/dev/null"),
    *("-c", "core.autocrlf=false", "-c", "core.fileMode=false"),
    *("-c", "core.excludesFile=/dev/null", "-c", "core.attributesFile=/dev/null"),
)


def recipe() -> Path:
    """In an installed package the recipe is inside it. In a clone it is in examples/."""
    package = Path(__file__).parent
    installed = package / "examples" / "pages"
    return installed if installed.is_dir() else package.parents[1] / "examples" / "pages"


async def build_repo(folder: Path) -> GitRepo:
    """Make a repo with the base on one branch and the change on another."""
    repo = GitRepo(folder)
    await repo.run(
        *IDENTITY,
        *("init", "--quiet", "--template=", "--object-format=sha1", f"--initial-branch={BASE}"),
    )
    await _commit(repo, "base", "Pages and archive", "2026-12-01T12:00:00Z")
    await repo.run(*IDENTITY, "switch", "--quiet", "--create", HEAD)
    await _commit(repo, "head", "Make pages faster", "2026-12-02T12:00:00Z")
    return repo


async def _commit(repo: GitRepo, version: str, message: str, date: str) -> None:
    shutil.copytree(
        recipe() / version,
        repo.folder,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    await repo.run(*IDENTITY, "add", "--all")
    await repo.run(*IDENTITY, "commit", "--quiet", "--message", message, dates=date)


def where_each_went(review: Review) -> str:
    """A list for the demo only: a real report counts what is held back and leaves it out."""
    names = {
        Lane.ALERT: "alert",
        Lane.INLINE: "inline",
        Lane.DIGEST: "digest",
        Lane.LOG: "held back",
    }
    rows = [
        (
            item.finding.id,
            names[item.placement.lane] + (", on top" if item.placement.is_pinned else ""),
            WORST_FIRST[0] if item.placement.is_critical else item.placement.severity,
            f"{item.finding.path}:{item.finding.line}",
        )
        for item in review.findings
    ]
    header = ("finding", "lane", "severity", "where")
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in [header, *rows]
    )

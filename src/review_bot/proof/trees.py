"""Write one version of the repo into a folder, for the container to use.

Straight from git objects, without ``git checkout-index``: that one would run filters that the
pull request's .gitattributes picks (Git LFS downloads from an address the pull request can set),
here on this machine and outside the container.
"""

import asyncio
import os
from pathlib import Path

from review_bot.repo.git_repo import LINK, REGULAR_FILES, GitError, GitRepo


async def export(repo: GitRepo, commit: str, folder: Path) -> None:
    """Fill the new folder. A submodule isn't part of the repo and is left out."""
    await asyncio.to_thread(folder.mkdir)
    entries = await repo.tree(commit)
    async with repo.blobs() as read:
        # Links come last, so that no file can be written through one.
        for entry in sorted(entries, key=lambda entry: entry.mode == LINK):
            if entry.mode not in {*REGULAR_FILES, LINK}:
                continue
            if {b"", b".", b".."}.intersection(entry.path.split(b"/")):
                raise GitError(f"the commit holds a path that leads out of it: {entry.path!r}")
            content = await read(entry.id)
            path = os.path.join(os.fsencode(folder), entry.path)
            await asyncio.to_thread(_write, path, content, entry.mode)


def _write(path: bytes, content: bytes, mode: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if mode == LINK:
        os.symlink(content, path)
        return
    with open(path, "xb") as file:
        file.write(content)
    os.chmod(path, 0o755 if mode == "100755" else 0o644)


def give(folder: Path, user: int, group: int) -> None:
    """Hand a folder to the container's user. Links themselves, never what they point to."""
    os.lchown(folder, user, group)
    for parent, folders, files in os.walk(folder):
        for name in (*folders, *files):
            os.lchown(os.path.join(parent, name), user, group)


async def remove(folder: Path) -> None:
    """Delete a folder that untrusted code wrote in. What can't be deleted is left behind.

    With rm, because Python's own way fails on folders nested thousands deep. A locked folder has
    to be unlocked first. By then the folder can't be a link, which chmod would follow: rm
    deletes one without a look at where it leads.
    """
    delete, unlock = ("rm", "-rf"), ("chmod", "-R", "u+rwx")
    for command in (delete, unlock, delete):
        process = await asyncio.create_subprocess_exec(
            *(*command, "--", str(folder)),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        if await process.wait() == 0 and command is delete:
            return

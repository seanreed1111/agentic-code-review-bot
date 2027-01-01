"""Read commits, files and changes from git objects.

Nothing is read from the working folder, so an uncommitted edit, a link or a .gitattributes file
in the pull request can't change what the bot sees. Git runs with an argument list, never a shell.
"""

import asyncio
import re
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from review_bot.models import Ref
from review_bot.repo.diff import (
    MAX_CHANGED_LINES,
    Change,
    FileChange,
    changed_lines,
    is_binary,
    skip_by_name,
    text_lines,
)

# Inside a git hook these point at another repository, and would win over the folder we run in.
# The second group would change the demo's commits. Git's settings by variable are left alone:
# a container may need them to trust a folder.
_UNSET = (
    *("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR"),
    *("GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_SHALLOW_FILE"),
    *("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"),
    *("GIT_DEFAULT_HASH", "GIT_TEMPLATE_DIR"),
)
CLEAN_ENV = ("env", *(part for name in _UNSET for part in ("-u", name)))
GIT = ("git", "--no-pager", "--no-replace-objects")
REGULAR_FILES = {"100644", "100755"}
LINK = "120000"
NO_FILE = "000000"
FILES_AT_ONCE = 8
NONE: Mapping[str, str] = MappingProxyType({})


class GitError(Exception):
    """Git couldn't do what was asked. The message is safe to show."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class TreeEntry:
    mode: str
    id: str  # of the blob, or the commit of a submodule
    path: bytes  # as git has it, which needn't be UTF-8


@dataclass(frozen=True)
class GitRepo:
    folder: Path

    async def run(
        self, *arguments: str, dates: str | None = None, variables: Mapping[str, str] = NONE
    ) -> bytes:
        """Run git. ``dates`` fixes both dates of a commit, for the demo and the test set."""
        given = dict(variables)
        if dates is not None:
            given |= {"GIT_AUTHOR_DATE": dates, "GIT_COMMITTER_DATE": dates}
        process = await asyncio.create_subprocess_exec(
            *(*CLEAN_ENV, *(f"{name}={value}" for name, value in given.items())),
            *(*GIT, *arguments),
            cwd=self.folder,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await process.communicate()
        if process.returncode != 0:
            detail = err.decode("utf-8", errors="replace").strip()
            raise GitError(f"git failed: {detail or process.returncode}", process.returncode)
        return out

    async def commit(self, ref: str) -> str:
        """The full id of a branch, tag or commit."""
        both = {f"refs/heads/{ref}", f"refs/tags/{ref}"}
        names = await self.run("for-each-ref", "--format=%(refname)", *sorted(both))
        if both <= set(_path(names).split("\n")):
            # Git would pick the tag, and anyone who can push one could empty a review.
            raise GitError(
                f"{ref!r} is both a branch and a tag. Use refs/heads/{ref} for the branch"
            )
        try:
            out = await self.run("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
        except GitError as error:
            raise GitError(f"there is no commit called {ref!r} here ({error})") from error
        commit = out.decode().strip()
        if not re.fullmatch(r"[0-9a-f]{40,64}", commit):  # "^main" means everything but main
            raise GitError(f"{ref!r} isn't the name of one commit")
        return commit

    async def merge_base(self, base: str, head: str) -> str:
        """The commit the pull request started from. Both arguments are full commit ids."""
        try:
            out = await self.run("merge-base", base, head)
        except GitError as error:
            if error.code != 1:
                raise
            raise GitError(
                "base and head have no commit in common. In a shallow clone, run "
                "`git fetch --unshallow` first"
            ) from error
        return out.decode().strip()

    async def name(self) -> str:
        """The repository's folder name, also from a folder inside it."""
        try:
            return Path(_path(await self.run("rev-parse", "--show-toplevel")).rstrip("\n")).name
        except GitError:  # a bare repository has no such folder
            return self.folder.resolve().name

    async def files(self, commit: str) -> dict[str, str | None]:
        """Every path and its blob id, or None for a link or a submodule."""
        return {
            _path(entry.path): entry.id if entry.mode in REGULAR_FILES else None
            for entry in await self.tree(commit)
        }

    async def tree(self, commit: str) -> list[TreeEntry]:
        """Everything in a commit, links and submodules too."""
        out = await self.run("ls-tree", "-r", "-z", "--full-tree", commit)
        found = []
        for entry in out.split(b"\0")[:-1]:
            about, _, path = entry.partition(b"\t")
            mode, _, id = about.decode().split()
            found.append(TreeEntry(mode, id, path))
        return found

    async def blob(self, blob: str) -> bytes:
        return await self.run("cat-file", "blob", blob)

    @asynccontextmanager
    async def blobs(self) -> AsyncGenerator[Callable[[str], Awaitable[bytes]]]:
        """Read many blobs through one git process, one after the other."""
        process = await asyncio.create_subprocess_exec(
            *(*CLEAN_ENV, *GIT, "cat-file", "--batch"),
            cwd=self.folder,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        asked, answers = process.stdin, process.stdout
        assert asked is not None
        assert answers is not None

        async def read(blob: str) -> bytes:
            asked.write(f"{blob}\n".encode())
            await asked.drain()
            header = (await answers.readline()).split()
            if len(header) != 3:  # "ID missing", or nothing when git has stopped
                raise GitError(f"git can't read {blob}")
            content = await answers.readexactly(int(header[2]) + 1)
            return content[:-1]

        try:
            yield read
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

    async def change(self, merge_base: str, head: str) -> Change:
        """What ``head`` changes since ``merge_base``, renames followed."""
        out = await self.run(
            *("diff-tree", "-r", "-z", "-M", "--raw", "--no-abbrev", "--no-commit-id"),
            *("-O/dev/null", merge_base, head, "--"),
        )
        limit = asyncio.Semaphore(FILES_AT_ONCE)

        async def read(entry: _RawEntry) -> FileChange:
            async with limit:
                return await self._file_change(entry)

        return Change(files=tuple(await asyncio.gather(*map(read, _raw_entries(out)))))

    async def _file_change(self, entry: "_RawEntry") -> FileChange:
        is_new, is_deleted = entry.old_mode == NO_FILE, entry.new_mode == NO_FILE
        file = FileChange(
            path=entry.new_path,
            old_path=None if is_new else entry.old_path,
            is_deleted=is_deleted,
        )
        if {entry.old_mode, entry.new_mode} - REGULAR_FILES - {NO_FILE}:
            return _skip(file, "link or submodule")
        old = b"" if is_new else await self.blob(entry.old_blob)
        new = b"" if is_deleted else await self.blob(entry.new_blob)
        if is_binary(old) or is_binary(new):
            return _skip(file, "binary file")
        if is_new or is_deleted:
            hunks = _whole_file("+" if is_new else "-", new if is_new else old)
        elif entry.old_blob == entry.new_blob:
            hunks = []
        else:
            hunks = await self._hunks(entry.old_blob, entry.new_blob)
        added, removed = changed_lines(hunks)
        file = FileChange(
            path=file.path,
            old_path=file.old_path,
            is_deleted=is_deleted,
            added=added,
            removed=removed,
            patch=_header(entry) + "".join(f"{line}\n" for line in hunks),
        )
        if reason := skip_by_name(file.path):
            return _skip(file, reason)
        if len(added) + len(removed) > MAX_CHANGED_LINES:
            return _skip(file, f"more than {MAX_CHANGED_LINES:,} changed lines")
        return file

    async def _hunks(self, old_blob: str, new_blob: str) -> list[str]:
        """Two blobs have no path, so no .gitattributes rule can hide or rewrite their change."""
        out = await self.run(
            *("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--text", "-U3"),
            *("--no-relative", "-O/dev/null", old_blob, new_blob, "--"),
        )
        lines = out.decode("utf-8", errors="replace").split("\n")[:-1]
        first = next((i for i, line in enumerate(lines) if line.startswith("@@ ")), len(lines))
        if first == len(lines):
            raise GitError("git showed no change between two versions that differ")
        return lines[first:]


@dataclass(frozen=True)
class GitCodeReader:
    """Reads files at the two commits of a review, and at no other."""

    repo: GitRepo
    commits: dict[Ref, str]
    _files: dict[Ref, dict[str, str | None]] = field(default_factory=dict)
    _lines: dict[tuple[Ref, str], Sequence[str] | None] = field(default_factory=dict)

    async def _paths(self, ref: Ref) -> dict[str, str | None]:
        if ref not in self._files:
            self._files[ref] = await self.repo.files(self.commits[ref])
        return self._files[ref]

    async def exists(self, ref: Ref, path: str) -> bool:
        return path in await self._paths(ref)

    async def read_lines(self, ref: Ref, path: str) -> Sequence[str] | None:
        blob = (await self._paths(ref)).get(path)
        if blob is None:
            return None
        if (ref, path) not in self._lines:
            content = await self.repo.blob(blob)
            self._lines[ref, path] = None if is_binary(content) else text_lines(content)
        return self._lines[ref, path]


@dataclass(frozen=True)
class _RawEntry:
    old_mode: str
    new_mode: str
    old_blob: str
    new_blob: str
    old_path: str
    new_path: str


def _raw_entries(out: bytes) -> Iterator[_RawEntry]:
    """Parse ``diff-tree --raw -z``: about, path, and a second path for a rename."""
    fields = iter(out.split(b"\0")[:-1])
    for about in fields:
        old_mode, new_mode, old_blob, new_blob, status = about.decode().removeprefix(":").split()
        old_path = _path(next(fields))
        new_path = _path(next(fields)) if status[0] in "RC" else old_path
        yield _RawEntry(old_mode, new_mode, old_blob, new_blob, old_path, new_path)


def _path(raw: bytes) -> str:
    """Bytes that aren't UTF-8 stay visible, so two such names can't become the same one."""
    return raw.decode("utf-8", errors="backslashreplace")


def _skip(file: FileChange, reason: str) -> FileChange:
    return FileChange(
        path=file.path,
        old_path=file.old_path,
        is_deleted=file.is_deleted,
        added=file.added,
        removed=file.removed,
        skipped=reason,
    )


def _whole_file(sign: str, content: bytes) -> list[str]:
    lines = text_lines(content)
    if not lines:
        return []
    span = f"1,{len(lines)}"
    header = f"@@ -0,0 +{span} @@" if sign == "+" else f"@@ -{span} +0,0 @@"
    return [header, *(sign + line for line in lines)]


def _header(entry: _RawEntry) -> str:
    """Paths as Python literals when they hold odd characters, so one can't fake a header."""
    old, new = (path if path.isprintable() else repr(path) for path in _sides(entry))
    mode = ""
    if NO_FILE not in (entry.old_mode, entry.new_mode) and entry.old_mode != entry.new_mode:
        mode = f"mode {entry.old_mode} became {entry.new_mode}\n"
    return f"{mode}--- {old}\n+++ {new}\n"


def _sides(entry: _RawEntry) -> tuple[str, str]:
    return (
        "/dev/null" if entry.old_mode == NO_FILE else f"a/{entry.old_path}",
        "/dev/null" if entry.new_mode == NO_FILE else f"b/{entry.new_path}",
    )

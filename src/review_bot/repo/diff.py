"""What a pull request changes: which files, and which lines on each side."""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from review_bot.models import Ref, SkippedFile

MAX_CHANGED_LINES = 2000
LOCKFILES = {
    "cargo.lock",
    "composer.lock",
    "gemfile.lock",
    "go.sum",
    "npm-shrinkwrap.json",
    "package-lock.json",
    "pdm.lock",
    "pipfile.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
    "yarn.lock",
}
# By name only. A "generated" comment inside a file could be written to dodge the review.
GENERATED_SUFFIXES = ("_pb2.py", "_pb2.pyi", "_pb2_grpc.py", ".min.js", ".min.css")
VENDORED_FOLDERS = {"_vendor", "node_modules", "site-packages", "third_party", "vendor", "vendored"}

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class FileChange:
    path: str  # on the head side, or the old path of a deleted file
    old_path: str | None  # None for a new file
    is_deleted: bool = False
    added: frozenset[int] = frozenset()  # line numbers on the head side
    removed: frozenset[int] = frozenset()  # line numbers on the base side
    patch: str = ""
    skipped: str | None = None  # why it isn't reviewed


@dataclass(frozen=True)
class Change:
    files: tuple[FileChange, ...]
    _touched: dict[tuple[Ref, str], frozenset[int]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        touched: dict[tuple[Ref, str], frozenset[int]] = {}
        for file in self.files:
            if not file.is_deleted:
                touched["head", file.path] = file.added
            if file.old_path is not None:
                touched["base", file.old_path] = file.removed
        object.__setattr__(self, "_touched", touched)

    def touches(self, ref: Ref, path: str, line: int) -> bool:
        """Whether the change added this head line, or removed this base line."""
        return line in self._touched.get((ref, path), frozenset())

    def old_path(self, path: str) -> str | None:
        """What a file of the head was called at the base, or None if it is new."""
        for file in self.files:
            if file.path == path and not file.is_deleted:
                return file.old_path
        return path

    @property
    def reviewed(self) -> tuple[FileChange, ...]:
        return tuple(file for file in self.files if file.skipped is None)

    @property
    def skipped(self) -> tuple[SkippedFile, ...]:
        return tuple(
            SkippedFile(path=file.path, reason=file.skipped)
            for file in self.files
            if file.skipped is not None
        )

    @property
    def patch(self) -> str:
        """The text of the change, without the files that aren't reviewed."""
        return "".join(file.patch for file in self.reviewed)


def text_lines(content: bytes) -> tuple[str, ...]:
    """Split as git counts lines: at newlines only, unlike str.splitlines()."""
    lines = content.decode("utf-8", errors="replace").split("\n")
    if lines[-1] == "":
        lines.pop()
    return tuple(line.removesuffix("\r") for line in lines)


def is_binary(content: bytes) -> bool:
    """Git's own test: a zero byte near the start."""
    return b"\0" in content[:8000]


def skip_by_name(path: str) -> str | None:
    parts = PurePosixPath(path.lower())
    if parts.name in LOCKFILES:
        return "lockfile"
    if parts.name.endswith(GENERATED_SUFFIXES):
        return "generated file"
    if VENDORED_FOLDERS.intersection(parts.parts[:-1]):
        return "vendored code"
    return None


def changed_lines(hunks: Sequence[str]) -> tuple[frozenset[int], frozenset[int]]:
    """Line numbers added on the head side and removed on the base side."""
    added: set[int] = set()
    removed: set[int] = set()
    lines = iter(hunks)
    for line in lines:
        header = _HUNK.match(line)
        if header:
            _read_hunk(lines, header, added, removed)
    return frozenset(added), frozenset(removed)


def _read_hunk(
    lines: Iterator[str], header: re.Match[str], added: set[int], removed: set[int]
) -> None:
    """Go by the counts in the header, so that no text in the code can pass for a new header."""
    old, new = int(header[1]), int(header[3])
    old_end = old + int(header[2] or 1)
    new_end = new + int(header[4] or 1)
    while old < old_end or new < new_end:
        line = next(lines)
        if line.startswith("\\"):  # "\ No newline at end of file"
            continue
        if line.startswith("-"):
            removed.add(old)
            old += 1
        elif line.startswith("+"):
            added.add(new)
            new += 1
        else:
            old += 1
            new += 1

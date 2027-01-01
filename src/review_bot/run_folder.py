"""One folder per review, with a file per stage. It shows why a finding landed where it did.

A file is written once and never changed, so no stage can rewrite what another one said.
"""

import asyncio
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, TypeAdapter, ValidationError

from review_bot.models import Model, RepoRules, StageStatus

_JSON: TypeAdapter[object] = TypeAdapter(object)


class RunInfo(Model):
    created_at: datetime  # UTC
    repo: str  # the folder's name, not its remote, whose address can hold a password
    base: str
    head: str
    merge_base: str
    source: str
    rules: RepoRules


class RunFolderError(Exception):
    """The folder doesn't hold what a step needs."""


@dataclass(frozen=True)
class RunFolder:
    path: Path

    @classmethod
    async def create(cls, runs_dir: Path, head: str) -> "RunFolder":
        """Only this user can open it: it holds the reviewed code."""
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = runs_dir / f"{stamp}-{head[:7]}-{secrets.token_hex(2)}"
        await asyncio.to_thread(path.mkdir, mode=0o700, parents=True)
        return cls(path)

    async def read[T](self, name: str, kind: type[T]) -> T:
        """Read a file that an earlier step left. It is checked like any other input."""
        try:
            content = await asyncio.to_thread((self.path / name).read_bytes)
            return TypeAdapter(kind).validate_json(content)
        except OSError as error:
            raise RunFolderError(f"{self.path / name} can't be read: {error.strerror}") from error
        except ValidationError as error:
            raise RunFolderError(
                f"{self.path / name} isn't what this version of the bot writes: "
                f"{error.error_count()} problems"
            ) from error

    def has(self, name: str) -> bool:
        return (self.path / name).exists()

    async def write_text(self, name: str, text: str) -> None:
        def write() -> None:
            with (self.path / name).open("x", encoding="utf-8", errors="replace") as file:
                file.write(text)

        await asyncio.to_thread(write)

    async def write(self, name: str, content: BaseModel | Mapping[str, BaseModel | None]) -> None:
        text = _JSON.dump_json(content, indent=2).decode()
        await self.write_text(name, f"{text}\n")

    async def write_status(self, status: StageStatus) -> None:
        await self.write(f"stage-{status.stage}.json", status)

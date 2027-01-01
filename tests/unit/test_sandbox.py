"""What the host does with what a container leaves behind. No Docker needed."""

import json
import os
import socket
import time
from pathlib import Path

import pytest

from review_bot.models import Outcome
from review_bot.proof import docker
from review_bot.proof.docker import LOCKED, Mount, image_tag
from review_bot.proof.sandbox import ReportedRun, ResultProblem, read_result

PASSED = {"outcome": "passed", "exception": None, "reached_cited_line": True}


def write(path: Path, content: object) -> Path:
    path.write_text(json.dumps(content))
    return path


def test_a_result_that_can_be_used(tmp_path: Path) -> None:
    found = read_result(write(tmp_path / "result", PASSED), ReportedRun)
    assert (found.outcome, found.reached_cited_line) == (Outcome.PASSED, True)


@pytest.mark.parametrize(
    "changes",
    [
        {"outcome": "absent"},
        {"outcome": "great"},
        {"exception": "Error\n# Heading"},
        {"exception": "<b>"},
        {"exception": "E" * 101},
        {"reached_cited_line": None},
        {"more": 1},
    ],
)
def test_a_result_that_says_something_it_may_not(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    with pytest.raises(ResultProblem, match="doesn't hold a result"):
        read_result(write(tmp_path / "result", PASSED | changes), ReportedRun)


def test_a_link_is_not_followed(tmp_path: Path) -> None:
    write(tmp_path / "of the host", PASSED)
    (tmp_path / "result").symlink_to(tmp_path / "of the host")
    with pytest.raises(ResultProblem, match="is a link"):
        read_result(tmp_path / "result", ReportedRun)


def test_what_is_not_a_plain_file(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")  # an ordinary read would wait for ever
    (tmp_path / "folder").mkdir()
    for name in ("pipe", "folder"):
        with pytest.raises(ResultProblem, match="isn't a plain file"):
            read_result(tmp_path / name, ReportedRun)
    with socket.socket(socket.AF_UNIX) as listening:
        listening.bind(str(tmp_path / "socket"))
        with pytest.raises(ResultProblem):
            read_result(tmp_path / "socket", ReportedRun)


def test_a_huge_file_an_empty_one_and_none_at_all(tmp_path: Path) -> None:
    with (tmp_path / "huge").open("wb") as file:
        file.truncate(50 * 1024**3)  # takes no space, and would fill the memory if read
    (tmp_path / "empty").touch()
    for name, why in (("huge", "too big"), ("empty", "without leaving"), ("none", "is gone")):
        with pytest.raises(ResultProblem, match=why):
            read_result(tmp_path / name, ReportedRun)


def test_a_path_cannot_add_an_option_to_a_mount() -> None:
    odd = Mount(Path('/a,readonly=false,"b'), "/work")
    assert str(odd) == '"type=bind","source=/a,readonly=false,""b","target=/work","readonly"'
    assert "readonly" not in str(Mount(Path("/a"), "/env", is_writable=True))


def test_an_image_is_only_used_if_this_machine_built_it() -> None:
    """Someone else could publish an image under the same name."""
    assert LOCKED[LOCKED.index("--pull") + 1] == "never"
    assert image_tag().startswith("review-bot-sandbox:")


@pytest.mark.parametrize("removing", ["sleep 60", "echo Error: No such container", "exit 0"])
async def test_a_docker_that_hangs_does_not_hang_the_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, removing: str
) -> None:
    """The clock inside the container is the first one. This is the second, for when it fails."""
    fake = tmp_path / "docker"
    fake.write_text(
        f'#!/bin/sh\necho "$1" >> {tmp_path}/calls\n'
        f'if [ "$1" = rm ]; then {removing}; else echo started; exec sleep 60; fi\n'
    )
    fake.chmod(0o755)
    monkeypatch.setattr(docker, "PROGRAM", str(fake))
    monkeypatch.setattr(docker, "GRACE_SECONDS", 0.5)
    monkeypatch.setattr(docker, "REMOVE_SECONDS", 0.5)
    started = time.monotonic()
    ended = await docker.run(
        "image",
        ["true"],
        options=(),
        variables={},
        mounts=(),
        user="1:1",
        folder="/",
        seconds=1,
    )
    assert time.monotonic() - started < 10
    assert (ended.is_out_of_time, ended.log) == (True, "started\n")
    calls = (tmp_path / "calls").read_text().split()
    assert calls == (["run", "rm", "rm"] if "No such" in removing else ["run", "rm"])

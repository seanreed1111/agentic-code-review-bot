"""The demo's output, and that what its findings file says about the code is true."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from review_bot.demo import FINDINGS, recipe
from review_bot.models import Outcome
from review_bot.scripted import ScriptedFinding, read_script

SCRIPT = read_script((recipe() / FINDINGS).read_text())


def demo(folder: Path, **variables: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "review_bot.cli", "demo"],
        cwd=folder,
        env={"HOME": str(folder), "PATH": "/usr/local/bin:/usr/bin:/bin", **variables},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_the_demo_shows_every_lane_and_the_counts(tmp_path: Path) -> None:
    done = demo(tmp_path)
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0] == "**2 critical, 1 inline, 1 in the digest, 1 held back.**"
    for lane in ("## Alert", "## Inline", "## Digest", "## Held back"):
        assert lane in lines
    assert [line.split()[0:3] for line in lines[-5:]] == [
        ["f1", "alert", "critical"],
        ["f5", "digest,", "on"],
        ["f2", "inline", "high"],
        ["f3", "digest", "medium"],
        ["f4", "held", "back"],
    ]
    assert "no model was called and no test was run" in done.stdout
    (run,) = (tmp_path / ".local/state/review-bot/runs").iterdir()
    assert done.stderr == f"Run folder: {run}\n"
    assert all(
        status["is_complete"] for status in json.loads((run / "review.json").read_text())["stages"]
    )


def test_the_demo_prints_the_same_every_time_whatever_git_is_set_to(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    (tmp_path / "odd").mkdir()
    # A git hook sets GIT_DIR, and the demo must not commit to that repository.
    elsewhere = {
        "GIT_DIR": str(tmp_path / "other.git"),
        "GIT_INDEX_FILE": "other-index",
        "GIT_OBJECT_DIRECTORY": str(tmp_path / "other-objects"),
        "GIT_AUTHOR_NAME": "Someone",
        "GIT_DEFAULT_HASH": "sha256",
    }
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "post-checkout").write_text("#!/bin/sh\nexit 1\n")
    (hooks / "post-checkout").chmod(0o755)
    (tmp_path / "odd" / ".gitconfig").write_text(
        "[user]\nname = Someone\n[commit]\ngpgSign = true\n[core]\nautocrlf = true\n"
        f"hooksPath = {hooks}\n"
        "[diff]\nnoprefix = true\nexternal = false\n[color]\nui = always\n"
    )
    want = demo(tmp_path / "plain")
    odd = demo(tmp_path / "odd", **elsewhere)
    assert odd.returncode == 0, odd.stderr
    assert odd.stdout == want.stdout
    assert not (tmp_path / "other.git").exists()


@pytest.mark.parametrize(
    "item", [item for item in SCRIPT.findings if item.test], ids=lambda item: item.finding.symbol
)
def test_the_recorded_test_results_are_what_really_happens(
    item: ScriptedFinding, tmp_path: Path
) -> None:
    """The demo runs no test, so this does, on both versions of the demo's own code."""
    assert item.test is not None
    assert item.runs is not None
    assert item.runs.at_merge_base is not None
    (tmp_path / "test_it.py").write_text(item.test.code)
    for version, recorded in (("head", item.runs.on_pr[0]), ("base", item.runs.at_merge_base)):
        done = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_it.py"],
            cwd=tmp_path,
            env={"PYTHONPATH": str(recipe() / version)},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert done.returncode == (1 if recorded.outcome is Outcome.FAILED else 0), done.stdout
        assert (f"FAILED test_it.py::{item.test.test_name}" in done.stdout) == (version == "head")
        if recorded.exception:
            assert recorded.exception in done.stdout

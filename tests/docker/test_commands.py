"""The commands themselves, on the demo's repo, with its tests run instead of read from a file."""

import asyncio
import json
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from review_bot.demo import BASE, FINDINGS, HEAD, build_repo, recipe
from review_bot.models import Impact, Reach, Verdict
from review_bot.scripted import Script, ScriptedFinding
from tests.repos import answer, cite, commit, draft, generated, new_repo

pytestmark = pytest.mark.docker


def review_bot(home: Path, folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "review_bot.cli", *arguments],
        cwd=folder,
        env={"HOME": str(home), "PATH": "/usr/local/bin:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


async def test_a_review_runs_the_tests_and_prove_repeats_it(tmp_path: Path) -> None:
    """The demo's recorded results are what really happens, and both commands find them."""
    (tmp_path / "repo").mkdir()
    await build_repo(tmp_path / "repo")
    recorded = json.loads((recipe() / FINDINGS).read_text())
    for item in recorded["findings"]:
        item.pop("runs", None)
    (tmp_path / "findings.json").write_text(json.dumps(recorded))

    options = ("--base", BASE, "--head", HEAD, "--findings", str(tmp_path / "findings.json"))
    done = review_bot(tmp_path, tmp_path / "repo", "review", *options)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("**2 critical, 1 inline, 1 in the digest, 1 held back.**")
    assert done.stdout.count("- **Test:** fails on this change and passes on the code before") == 2
    assert "Tests without a recorded result go to a locked container." in done.stdout
    (first,) = (tmp_path / ".local/state/review-bot/runs").iterdir()
    assert not (first / "sandbox").exists()

    again = tmp_path / "again"
    again.mkdir(mode=0o700)
    for name in ("run.json", "findings.json", "tests.json"):
        shutil.copy(first / name, again / name)
    proved = review_bot(tmp_path, tmp_path / "repo", "prove", "--run", str(again))
    assert (proved.returncode, proved.stderr) == (0, "")
    said = "regression. failed 3 of 3 times on the change and passed on the code before it"
    assert proved.stdout == f"f1: {said}\nf2: {said}\n"
    kept = [json.loads((folder / "proofs.json").read_text()) for folder in (first, again)]
    for proofs in kept:
        for proof in proofs.values():
            del proof["log_tail"]  # it holds how long the test took
    assert kept[0] == kept[1]

    twice = review_bot(tmp_path, tmp_path / "repo", "prove", "--run", str(again))
    assert twice.returncode == 2
    assert "already has its proofs" in twice.stderr


async def one_finding(folder: Path, code: str) -> tuple[str, ...]:
    """A repo, a file with one finding and this test for it, and the options to review it."""
    (folder / "repo").mkdir()
    repo = await new_repo(folder / "repo", {"app.py": "x = 1\n"})
    await commit(repo, {"app.py": "x = 2\n"}, branch="pr")
    line = cite("app.py", 1, "x = 2")
    item = ScriptedFinding(
        finding=draft(line),
        verification=answer(Verdict.UPHELD, Impact.WRONG_RESULT, Reach.NORMAL_USE, line),
        test=generated(code),
    )
    findings = folder / "findings.json"
    findings.write_text(Script(findings=(item,)).model_dump_json())
    return "review", "--base", "main", "--head", "pr", "--findings", str(findings)


async def test_a_proxy_password_of_this_machine_stays_out(tmp_path: Path) -> None:
    """Docker puts the proxies from its settings in every container, unless it is told not to."""
    options = await one_finding(
        tmp_path,
        """
import pathlib
import app

def test_it():
    if "FAKEFAKEFAKE" in pathlib.Path("/proc/self/environ").read_text():
        raise ValueError
    assert app.x == 1
""",
    )
    proxy = "http://user:FAKEFAKEFAKE-password@proxy.invalid:3128"
    names = ("httpProxy", "httpsProxy", "ftpProxy", "allProxy", "noProxy")
    settings = {"proxies": {"default": dict.fromkeys(names, proxy)}}
    (tmp_path / ".docker").mkdir()
    (tmp_path / ".docker" / "config.json").write_text(json.dumps(settings))
    done = review_bot(tmp_path, tmp_path / "repo", *options)
    assert "passes on the code before it" in done.stdout, done.stdout


@pytest.mark.parametrize("how", [signal.SIGTERM, signal.SIGINT])
async def test_stopping_the_command_leaves_nothing_behind(
    tmp_path: Path, how: signal.Signals
) -> None:
    options = await one_finding(tmp_path, "def test_it():\n    while True: pass\n")
    running = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "review_bot.cli", *options),
        cwd=tmp_path / "repo",
        env={"HOME": str(tmp_path), "PATH": "/usr/local/bin:/usr/bin:/bin"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    runs = tmp_path / ".local/state/review-bot/runs"

    def containers() -> list[str]:
        mounted = [f"volume={folder / 'sandbox' / 'head'}" for folder in runs.glob("*")]
        command = ["docker", "ps", "--all", "--quiet", "--filter", *(mounted or ["name=none"])]
        return subprocess.run(command, capture_output=True, text=True, check=True).stdout.split()

    async with asyncio.timeout(60):
        while len(containers()) < 3:  # noqa: ASYNC110
            await asyncio.sleep(0.1)
    running.send_signal(how)
    async with asyncio.timeout(40):
        _, said = await running.communicate()
    assert (running.returncode, said) == (130, b"review-bot: stopped\n")
    assert containers() == []
    (folder,) = runs.iterdir()
    assert not (folder / "sandbox").exists()

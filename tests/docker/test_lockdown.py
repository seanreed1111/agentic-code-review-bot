"""Try to get out of the container, from the seat of someone who controls the code in it.

Each attack is a test that passes only when the attack fails, so the sandbox reports "passed".
"""

import asyncio
import subprocess
import time
from collections.abc import AsyncGenerator
from contextlib import suppress
from dataclasses import replace

import pytest
import pytest_asyncio

from review_bot.models import Outcome, Proof
from review_bot.proof.sandbox import DockerSandbox
from tests.docker.proving import sandbox, target, two_versions
from tests.repos import about, generated

pytestmark = [pytest.mark.docker, pytest.mark.asyncio(loop_scope="module")]

APP = "def run():\n    return 1\n"
CANARY = "FAKEFAKEFAKE-only-on-the-host"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def ready(tmp_path_factory: pytest.TempPathFactory) -> AsyncGenerator[DockerSandbox]:
    folder = tmp_path_factory.mktemp("lockdown")
    (folder / "canary").write_text(CANARY)
    (folder / "repo").mkdir()
    (folder / "repo" / "passwd").symlink_to("/etc/passwd")
    (folder / "repo" / "canary").symlink_to(folder / "canary")
    (folder / "repo" / "up").symlink_to("../../..")
    repo = await two_versions(folder / "versions", {"app.py": APP}, {"app.py": APP + "\n"})
    for name in ("passwd", "canary", "up"):
        (folder / "repo" / name).rename(repo.folder / name)
    await repo.run("add", "--all")
    await repo.run(
        *("-c", "user.name=Test", "-c", "user.email=test@example.invalid"),
        *("commit", "--quiet", "--message", "links"),
    )
    async with sandbox(await target(repo, folder / "sandbox"), runs=1) as opened:
        yield opened


async def attack(ready: DockerSandbox, body: str) -> None:
    """Run ``body`` in the container. It has to pass, which means that it got nowhere."""
    lines = "".join(f"    {line}\n" for line in body.strip("\n").split("\n"))
    code = (
        "import os, pathlib, socket, subprocess, sys\nimport pytest\nfrom app import run\n"
        f"def test_it():\n    run()\n{lines}"
    )
    shown = await ready.prove(about("app.py", 2), generated(code))
    assert shown.proof is Proof.NOT_SHOWN, (shown.reason, shown.log_tail)


async def test_no_network(ready: DockerSandbox) -> None:
    await attack(
        ready,
        """
assert os.listdir("/sys/class/net") == ["lo"]
for address in (("1.1.1.1", 53), ("172.17.0.1", 80), ("169.254.169.254", 80)):
    with pytest.raises(OSError):
        socket.create_connection(address, 2)
with pytest.raises(OSError):
    socket.getaddrinfo("pypi.org", 443)
""",
    )


async def test_nothing_to_write_to_but_its_result_and_memory(ready: DockerSandbox) -> None:
    await attack(
        ready,
        """
found = set()
for parent, folders, _ in os.walk("/"):
    if parent in ("/proc", "/sys"):
        folders[:] = []
        continue
    folders[:] = [f for f in folders if not os.path.islink(os.path.join(parent, f))]
    path = pathlib.Path(parent, "written-by-a-test")
    try:
        path.write_text("x")
    except OSError:
        continue
    found.add(parent)
    path.unlink()
in_memory = {"/tmp", "/dev/shm"}
assert in_memory == {p for p in found if not p.startswith("/tmp/") and p != "/dev/mqueue"}, found
for name in ("/out/other", "/work/app.py", "/env/venv/pyvenv.cfg", "/proof/proof_plugin.py"):
    with pytest.raises(OSError):
        open(name, "w")
""",
    )


async def test_not_root_and_no_way_to_become_it(ready: DockerSandbox) -> None:
    await attack(
        ready,
        """
assert 0 not in (os.getuid(), os.geteuid(), os.getgid(), os.getegid(), *os.getgroups())
status = dict(
    line.split(":", 1) for line in pathlib.Path("/proc/self/status").read_text().splitlines()
)
assert {int(status[name], 16) for name in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")} == {0}
assert status["NoNewPrivs"].strip() == "1"
assert status["Seccomp"].strip() == "2"
for become_root in (lambda: os.setuid(0), lambda: os.mknod("/tmp/disk", 0o60600, 2048)):
    with pytest.raises(OSError):
        become_root()
assert subprocess.run(["su", "-c", "id"], capture_output=True, input=b"").returncode != 0
assert not pathlib.Path("/var/run/docker.sock").exists()
""",
    )


async def test_few_processes(ready: DockerSandbox) -> None:
    await attack(
        ready,
        """
started = []
with pytest.raises(OSError):
    for _ in range(300):
        started.append(subprocess.Popen(["sleep", "20"]))
for each in started:
    each.kill()
    each.wait()
assert 100 < len(started) < 256
""",
    )


async def test_none_of_this_machine_s_variables(ready: DockerSandbox) -> None:
    await attack(
        ready,
        """
import json
named = ("HOME", "PYTHONDONTWRITEBYTECODE", "PYTHONPATH", "PATH", "HOSTNAME", "LANG", "GPG_KEY")
image = ("PYTHON_VERSION", "PYTHON_SHA256", "SSL_CERT_FILE", "PIP_CERT")
pytest_own = ("PYTEST_VERSION", "PYTEST_CURRENT_TEST")
variables = pathlib.Path("/proc/self/environ").read_text().split("\\0")[:-1]
held = {name: value for name, value in (each.split("=", 1) for each in variables) if value}
assert set(held) <= {*named, *image, *pytest_own}, held
""",
    )


async def test_a_link_in_the_repo_leads_into_the_container(ready: DockerSandbox) -> None:
    await attack(
        ready,
        """
assert pathlib.Path("passwd").read_text() == pathlib.Path("/etc/passwd").read_text()
assert os.path.islink("canary")
with pytest.raises(FileNotFoundError):
    open("canary")
assert sorted(os.listdir("up")) == sorted(os.listdir("/"))
""",
    )


async def test_the_result_cannot_become_a_link_or_fill_the_disk(ready: DockerSandbox) -> None:
    await attack(
        ready,
        """
result = pathlib.Path("/out/result.json")
for swap in (result.unlink, lambda: result.rename("/out/gone"), lambda: os.symlink("/", "/out/a")):
    with pytest.raises(OSError):
        swap()
import signal
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
with result.open("wb") as file, pytest.raises(OSError):
    for _ in range(11):
        file.write(b"x" * 1024 * 1024)
        file.flush()
result.write_bytes(b"")
""",
    )


@pytest.mark.parametrize(
    ("left", "reason"),
    [
        ("b'x' * 2_000_000", "too big to be real"),
        ("b'not json'", "doesn't hold a result"),
        ('b\'{"outcome":"absent","exception":null,"reached_cited_line":true}\'', "doesn't hold"),
        ("b'[' * 900_000", "doesn't hold a result"),
    ],
    ids=["huge", "text", "an answer only the host may give", "nested"],
)
async def test_a_faked_result_that_cannot_be_right(
    ready: DockerSandbox, left: str, reason: str
) -> None:
    code = f"import os\ndef test_it():\n    open('/out/result.json', 'wb').write({left})\n"
    shown = await ready.prove(about("app.py", 2), generated(f"{code}    vars(os)['_exit'](1)\n"))
    assert (shown.proof, shown.on_pr[0].outcome) == (Proof.INCONCLUSIVE, Outcome.BROKEN)
    assert reason in shown.reason


def containers(ready: DockerSandbox) -> list[str]:
    mounted = f"volume={ready.target.workspace / 'head'}"
    command = ["docker", "ps", "--all", "--quiet", "--filter", mounted]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.split()


@pytest.mark.parametrize(
    "body",
    [
        "while True: pass",
        "while True: print('x' * 1000)",
        "import signal; signal.pthread_sigmask(signal.SIG_BLOCK, range(1, 65)); signal.pause()",
        "while True:\n        try: os.fork()\n        except OSError: pass",
        "if os.fork(): vars(os)['_exit'](0)\n    os.setsid()\n    while True: pass",
    ],
    ids=["loop", "endless output", "deaf to signals", "fork bomb", "left behind"],
)
async def test_what_never_ends_is_stopped(ready: DockerSandbox, body: str) -> None:
    started = time.monotonic()
    code = f"import os\ndef test_it():\n    {body}\n"
    shown = await replace(ready, timeout_seconds=4).prove(about("app.py", 2), generated(code))
    assert time.monotonic() - started < 20
    assert shown.proof is Proof.INCONCLUSIVE
    assert len(shown.log_tail) <= 4000
    assert containers(ready) == []


async def test_too_much_memory(ready: DockerSandbox) -> None:
    code = "def test_it():\n    held = [bytearray(64 * 1024 * 1024) for _ in range(100)]\n"
    shown = await ready.prove(about("app.py", 2), generated(code))
    assert shown.proof is Proof.INCONCLUSIVE
    assert "ran out of memory" in shown.reason


async def test_stopping_the_review_stops_its_containers(ready: DockerSandbox) -> None:
    code = generated("def test_it():\n    while True: pass\n")
    running = asyncio.create_task(ready.prove(about("app.py", 2), code))
    async with asyncio.timeout(20):
        while not containers(ready):  # noqa: ASYNC110
            await asyncio.sleep(0.1)
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running
    assert containers(ready) == []


async def test_the_tests_above_can_fail(ready: DockerSandbox) -> None:
    """If an attack did work, its assertion would say so."""
    with pytest.raises(AssertionError, match="== 0"):
        await attack(ready, "assert os.getuid() == 0")

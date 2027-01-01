"""Start locked containers, and stop them in time. Docker is called with argument lists only.

A container gets none of this machine's variables, no rights, a system it can't write to, and
limits on memory, processor and processes. What it prints is untrusted, and only the end is kept.
"""

import asyncio
import hashlib
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

DOCKERFILE = Path(__file__).with_name("Dockerfile")
LOG_TAIL = 4000  # characters
PROGRAM = "docker"
GRACE_SECONDS = 15  # for starting and stopping, on top of the limit inside the container
REMOVE_SECONDS = 15
BUILD_SECONDS = 900
COULD_NOT_START = 125  # Docker's own exit code
KILLED = 137

# Docker adds these to every container when ~/.docker/config.json has a proxy, password included.
_PROXIES = ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "ALL_PROXY", "NO_PROXY")
LOCKED = (
    *("--rm", "--pull", "never", "--log-driver", "none"),
    *("--read-only", "--tmpfs", "/tmp:size=256m"),
    *("--cap-drop", "ALL", "--security-opt", "no-new-privileges"),
    *("--pids-limit", "256", "--memory", "2g", "--memory-swap", "2g", "--cpus", "2"),
    *(part for name in _PROXIES for part in ("--env", f"{name}=", "--env", f"{name.lower()}=")),
)


class DockerProblem(Exception):
    """Docker can't do its part, or the project can't be installed. Nobody's test is at fault."""

    def __init__(self, reason: str, log: str = "") -> None:
        super().__init__(reason)
        self.log = log


@dataclass(frozen=True)
class Mount:
    source: Path
    target: str
    is_writable: bool = False

    def __str__(self) -> str:
        fields = ["type=bind", f"source={self.source}", f"target={self.target}"]
        if not self.is_writable:
            fields.append("readonly")
        # Docker reads this as one line of CSV, so a comma in a path needs quotes.
        return ",".join('"' + field.replace('"', '""') + '"' for field in fields)


@dataclass(frozen=True)
class Ended:
    code: int
    is_out_of_time: bool
    log: str  # the end of what it printed, untrusted


def image_tag() -> str:
    """Another Dockerfile is another image, so an old one is never used by mistake."""
    return f"review-bot-sandbox:{hashlib.sha256(DOCKERFILE.read_bytes()).hexdigest()[:12]}"


async def ready_image() -> str:
    """The name of the image, built first if this machine doesn't have it yet."""
    try:
        code, log = await _docker("version", "--format", "{{.Server.Version}}", seconds=30)
    except FileNotFoundError as error:
        raise DockerProblem("Docker isn't installed") from error
    if code != 0:
        raise DockerProblem("Docker isn't running, or this user may not use it", log)
    tag = image_tag()
    code, _ = await _docker("image", "inspect", "--format", "{{.Id}}", tag, seconds=30)
    if code == 0:
        return tag
    # The Dockerfile goes in on standard input, so the build sees no file of this machine.
    code, log = await _docker(
        *("build", "--tag", tag, "-"), seconds=BUILD_SECONDS, text=DOCKERFILE.read_bytes()
    )
    if code != 0:
        raise DockerProblem("the image for the container couldn't be built", log)
    return tag


async def run(
    image: str,
    command: Sequence[str],
    *,
    options: Sequence[str],
    variables: Mapping[str, str],
    mounts: Sequence[Mount],
    user: str,
    folder: str,
    seconds: int,
) -> Ended:
    """Run one container to its end, or stop it. Two clocks: one inside it, and one out here."""
    name = f"review-bot-{secrets.token_hex(8)}"
    clock = asyncio.get_running_loop().time
    started = clock()
    code, log = await _docker(
        *("run", "--name", name, *LOCKED, *options, "--user", user, "--workdir", folder),
        *(part for key, value in variables.items() for part in ("--env", f"{key}={value}")),
        *(part for mount in mounts for part in ("--mount", str(mount))),
        image,
        *("timeout", "-s", "KILL", str(seconds), *command),
        seconds=seconds + GRACE_SECONDS,
        container=name,
    )
    if code == COULD_NOT_START:
        raise DockerProblem("Docker couldn't start the container", log)
    is_out_of_time = code is None or (code == KILLED and clock() - started >= seconds)
    return Ended(KILLED if code is None else code, is_out_of_time, log)


async def _docker(
    *arguments: str, seconds: float, text: bytes | None = None, container: str | None = None
) -> tuple[int | None, str]:
    """The exit code, or None if it took too long, and the end of what was printed."""
    process = await asyncio.create_subprocess_exec(
        PROGRAM,
        *arguments,
        stdin=asyncio.subprocess.DEVNULL if text is None else asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    tail = bytearray()
    try:
        async with asyncio.timeout(seconds):
            if process.stdin is not None and text is not None:
                process.stdin.write(text)
                process.stdin.close()
            await _keep_tail(process.stdout, tail)
            return await process.wait(), _text(tail)
    except TimeoutError:
        return None, _text(tail)
    finally:
        if process.returncode is None:  # too slow, or the review was stopped
            process.kill()
            await process.wait()
            if container is not None:  # it outlives the command that started it
                await _remove(container)


async def _remove(container: str) -> None:
    """Twice if need be: Docker may still have been making it. Then the limit inside it is left."""
    _, said = await _docker("rm", "--force", container, seconds=REMOVE_SECONDS)
    if "No such container" in said:
        await asyncio.sleep(1)
        await _docker("rm", "--force", container, seconds=REMOVE_SECONDS)


async def _keep_tail(stream: asyncio.StreamReader | None, tail: bytearray) -> None:
    assert stream is not None
    while chunk := await stream.read(65536):
        tail += chunk
        del tail[: -4 * LOG_TAIL]  # a character takes at most four bytes


def _text(tail: bytearray) -> str:
    return tail.decode("utf-8", errors="replace")[-LOG_TAIL:]

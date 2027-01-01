"""Install small projects of each kind, also ones that don't want to be tested."""

from pathlib import Path

import pytest

from review_bot.models import ProjectRule, Proof, ProofResult, RepoRules
from tests.docker.proving import sandbox, target, two_versions
from tests.repos import Files, about, generated

pytestmark = pytest.mark.docker

GOOD, BAD = "def run():\n    return 1\n", "def run():\n    return 2\n"
PYPROJECT = """
[project]
name = "shop"
version = "1.0"
requires-python = ">=3.12"

[build-system]
requires = []
build-backend = "backend"
backend-path = ["."]
"""
LOCK = """version = 1
revision = 3
requires-python = ">=3.12"

[[package]]
name = "shop"
version = "1.0"
source = { editable = "." }
"""
# A build backend of the project's own: whoever writes the pull request runs code here.
BACKEND = """
import os, pathlib, zipfile

def build_editable(folder, config_settings=None, metadata_directory=None):
    EXTRA
    with zipfile.ZipFile(f"{folder}/shop-1.0-py3-none-any.whl", "w") as wheel:
        wheel.writestr("shop.pth", "/work/SOURCE")
        wheel.writestr("shop-1.0.dist-info/METADATA", "Metadata-Version: 2.1\\nName: shop\\nVersion: 1.0\\n")
        wheel.writestr("shop-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n")
        wheel.writestr("shop-1.0.dist-info/RECORD", "")
    return "shop-1.0-py3-none-any.whl"
"""  # noqa: E501


def project(folder: str = "", extra: str = "pass") -> Files:
    """Installed from src/, so that the test finds the code only if the install worked."""
    backend = BACKEND.replace("EXTRA", extra).replace("SOURCE", f"{folder}src")
    return {
        f"{folder}pyproject.toml": PYPROJECT,
        f"{folder}uv.lock": LOCK,
        f"{folder}backend.py": backend,
    }


async def prove(
    folder: Path, files: Files, path: str, code: str, rules: RepoRules | None = None
) -> ProofResult:
    repo = await two_versions(folder, {**files, path: GOOD}, {path: BAD})
    aim = await target(repo, folder / "sandbox", rules)
    async with sandbox(aim, runs=1) as ready:
        shown = await ready.prove(about(path, 2), generated(code))
    assert not aim.workspace.exists()
    return shown


TEST = "from shop import run\ndef test_it():\n    assert run() == 1\n"


@pytest.mark.parametrize("folder", ["", "services/a shop, and more/"])
async def test_a_project_is_installed_from_its_lockfile(tmp_path: Path, folder: str) -> None:
    shown = await prove(tmp_path, project(folder), f"{folder}src/shop.py", TEST)
    assert shown.proof is Proof.REGRESSION, (shown.reason, shown.log_tail)


async def test_what_an_install_script_can_see_and_leave_behind(tmp_path: Path) -> None:
    """It has a network, so there must be nothing worth sending. Then it locks a folder."""
    extra = """held = {name for name, value in os.environ.items() if value}
    wanted = ("KEY", "TOKEN", "SECRET", "ANTHROPIC", "GITHUB", "PROXY")
    assert not [name for name in held if any(w in name for w in wanted) and name != "GPG_KEY"], held
    assert os.getuid() != 0
    left = set(os.listdir("/work")) - {"__pycache__"}
    assert left == {"backend.py", "pyproject.toml", "src", "uv.lock"}, left
    locked = pathlib.Path("/work/locked/inner")
    locked.mkdir(parents=True)
    (locked / "file").write_text("x")
    os.symlink("/etc", "/work/locked/link")
    os.chmod(locked, 0)
    os.chmod("/work/locked", 0)"""
    shown = await prove(tmp_path, project(extra=extra), "src/shop.py", TEST)
    assert shown.proof is Proof.REGRESSION, (shown.reason, shown.log_tail)


async def test_folders_too_deep_to_delete_the_usual_way(tmp_path: Path) -> None:
    """Where AppArmor guards the container, as on Ubuntu, it can't make a path over 4,096 bytes.

    Seen from the host such a path is longer still, so as deep as it gets is deep enough.
    """
    extra = """os.chdir("/env")
    depth = 0
    try:
        for depth in range(3000):
            os.mkdir("deep")
            os.chdir("deep")
    except OSError:
        pass
    assert depth > 500, depth
    os.chdir("/work")"""
    shown = await prove(tmp_path, project(extra=extra), "src/shop.py", TEST)
    assert shown.proof is Proof.REGRESSION, (shown.reason, shown.log_tail)


async def test_a_project_that_does_not_install(tmp_path: Path) -> None:
    files = project() | {"uv.lock": None}
    del files["uv.lock"]
    shown = await prove(tmp_path, files, "src/shop.py", TEST)
    assert (shown.proof, shown.needs_repair) == (Proof.INCONCLUSIVE, False)
    assert shown.reason == "the change couldn't be installed"
    assert "uv.lock" in shown.log_tail


async def test_code_without_a_project_uses_the_folders_in_the_rules(tmp_path: Path) -> None:
    rules = RepoRules(projects=(ProjectRule(path="tools", import_paths=("lib",)),))
    shown = await prove(tmp_path, {}, "tools/lib/shop.py", TEST, rules)
    assert shown.proof is Proof.REGRESSION, (shown.reason, shown.log_tail)


async def test_without_such_a_rule_the_code_is_not_found(tmp_path: Path) -> None:
    shown = await prove(tmp_path, {}, "tools/lib/shop.py", TEST)
    assert (shown.proof, shown.needs_repair) == (Proof.INCONCLUSIVE, True)
    assert "ModuleNotFoundError" in shown.reason


async def test_an_older_python_is_named_as_the_reason(tmp_path: Path) -> None:
    older = PYPROJECT.replace(">=3.12", "==3.11.*")
    files = project() | {"pyproject.toml": older, "uv.lock": LOCK.replace(">=3.12", "==3.11.*")}
    shown = await prove(tmp_path, files, "src/shop.py", TEST)
    assert shown.reason == "the project runs on a Python older than 3.12", shown.log_tail
    assert not shown.needs_repair

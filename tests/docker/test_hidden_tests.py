"""`eval check` in real containers, on cases from a made-up source repo."""

from pathlib import Path

import pytest

from review_bot.evaluation.cases import Case
from review_bot.evaluation.check import Checked, check_cases
from tests.sources import HIDDEN_TEST, Source, about, source_repo, write_case

pytestmark = pytest.mark.docker


@pytest.fixture
async def source(tmp_path: Path) -> Source:
    return await source_repo(tmp_path / "github")


async def check(source: Source, folder: Path, *cases: Case) -> dict[str, Checked]:
    builder = source.builder(folder / "scratch")
    found = check_cases(cases, builder, folder / "work", timeout_seconds=20)
    return {each.case.name: each async for each in found}


def case(source: Source, folder: Path, name: str, test: str, path: str = "test_hidden.py") -> Case:
    return write_case(folder / name, about(source.fix), hidden={f"tests/{path}": test})


async def test_hidden_tests_have_to_tell_the_versions_apart(source: Source, tmp_path: Path) -> None:
    skipped = "import pytest\n" + HIDDEN_TEST.replace("def", "@pytest.mark.skip\ndef")
    endless = HIDDEN_TEST.replace("    assert", "    while True: 1\n    assert")
    cases = [
        case(source, tmp_path, "good", HIDDEN_TEST),
        case(source, tmp_path, "blind", HIDDEN_TEST.replace("[1, 2]", "[0, 3]")),
        case(source, tmp_path, "skips", skipped),
        case(source, tmp_path, "imports", HIDDEN_TEST.replace("total\n", "totals\n", 1)),
        case(source, tmp_path, "hangs", endless),
        case(source, tmp_path, "nameless", HIDDEN_TEST, path="hidden.py"),
    ]
    found = await check(source, tmp_path, *cases)
    assert found["good"].problems == ()
    assert found["good"].tests == 1
    assert found["blind"].problems == ("tests/test_hidden.py::test_it has passed on the change",)
    assert found["skips"].problems[0] == (
        "tests/test_hidden.py::test_it has broken before the change"
    )
    assert "has broken before the change" in found["imports"].problems[0]
    assert "ImportError" in found["imports"].log
    assert "still running after 20 seconds" in found["hangs"].problems[0]
    assert found["nameless"].problems == ("none of its hidden files is called test_*.py",)


async def test_a_hidden_test_is_locked_in_too(source: Source, tmp_path: Path) -> None:
    """It gets the project's own conftest.py, and still no network and nothing to write to."""
    test = HIDDEN_TEST + (
        "\n\ndef test_locked(shop):\n"
        "    import os, pathlib, socket, pytest\n"
        "    assert os.getuid() != 0 and os.listdir('/sys/class/net') == ['lo']\n"
        "    with pytest.raises(OSError):\n"
        "        socket.create_connection(('1.1.1.1', 53), 2)\n"
        "    with pytest.raises(OSError):\n"
        "        pathlib.Path(__file__).write_text('')\n"
        "    assert shop([1, 2]) == 3\n"
    )
    conftest = "import pytest, shop as s\n\n\n@pytest.fixture\ndef shop():\n    return s.total\n"
    hidden = {"tests/test_hidden.py": test, "tests/conftest.py": conftest}
    locked = write_case(tmp_path / "locked", about(source.fix), hidden=hidden)
    found = await check(source, tmp_path, locked)
    assert found["locked"].problems == (), found["locked"].log
    assert found["locked"].tests == 2

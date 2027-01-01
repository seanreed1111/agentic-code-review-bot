"""Every row of the proof table, and which lines count as the cited code, in real containers."""

from collections.abc import AsyncGenerator
from dataclasses import replace

import pytest
import pytest_asyncio

from review_bot.models import Outcome, Proof
from review_bot.proof.sandbox import DockerSandbox
from tests.docker.proving import sandbox, target, two_versions
from tests.repos import about, generated, line_of

pytestmark = [pytest.mark.docker, pytest.mark.asyncio(loop_scope="module")]

BEFORE = '''"""Small sums."""

import math


def pages(items, size):
    """Every item gets a page."""
    return math.ceil(items / size)


def half(number):
    return number // 2


def total(
    first,
    second,
):
    return sum(
        [
            first,
            second,
        ]
    )


class Shelf:
    def __init__(self):
        self.size = 5

    @property
    def width(self):
        return self.size + 1

    @width.setter
    def width(self, value):
        self.size = value


class Basket(list):
    pass
'''
AFTER = '''"""Small sums."""

import random

LIMIT = 10


def pages(items, size):
    """Every item gets a page."""
    return items // size


def half(number):
    return number // 2


def total(
    first,
    second,
):
    return sum(
        [
            first,
            first,
        ]
    )


def double(number):
    return number + 2


def coin():
    return random.random() < 0.5


class Shelf:
    def __init__(self):
        self.size = 5

    @property
    def width(self):
        return self.size + 1

    @width.setter
    def width(self, value):
        self.size = value


class Basket(list):
    def __len__(self):
        return 0
'''


MOVED = "def third(items):\n    return items[3]\n"
MARKED = "\ufeffdef run():\n    return 2\n"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def ready(tmp_path_factory: pytest.TempPathFactory) -> AsyncGenerator[DockerSandbox]:
    folder = tmp_path_factory.mktemp("table")
    repo = await two_versions(
        folder,
        {"app.py": BEFORE, "old.py": MOVED, "marked.py": MARKED},
        {
            "app.py": AFTER,
            "new.py": "x = 2\n",
            "old.py": None,
            "moved.py": f"{MOVED}\n",
            "marked.py": f"{MARKED}\n",
        },
    )
    async with sandbox(await target(repo, folder / "sandbox")) as opened:
        yield opened


def here(part: str) -> int:
    return line_of(AFTER, part)


PAGES = "from app import pages\ndef test_it():\n    assert pages(101, 50) == 3\n"
HALF = "from app import half\ndef test_it():\n    assert half(3) == 1.5\n"
DOUBLE = "from app import double\ndef test_it():\n    assert double(5) == 10\n"


async def test_fails_on_the_change_only(ready: DockerSandbox) -> None:
    shown = await ready.prove(about("app.py", here("items // size")), generated(PAGES, source=None))
    assert (shown.proof, shown.needs_repair) == (Proof.REGRESSION, False)
    assert shown.reason == ("failed 3 of 3 times on the change and passed on the code before it")
    assert "assert 2 == 3" in shown.log_tail


@pytest.mark.parametrize(
    ("code", "line", "proof", "before"),
    [
        (DOUBLE, "number + 2", Proof.NEW_CODE, Outcome.ABSENT),
        (HALF, "number // 2", Proof.PRE_EXISTING, Outcome.FAILED),
    ],
    ids=["new code", "was there before"],
)
async def test_without_a_source_for_the_right_answer_only_a_regression_counts(
    ready: DockerSandbox, code: str, line: str, proof: Proof, before: Outcome
) -> None:
    finding = about("app.py", here(line))
    shown = await ready.prove(finding, generated(code))
    assert (shown.proof, shown.needs_repair) == (proof, False)
    assert shown.at_merge_base is not None
    assert shown.at_merge_base.outcome is before
    unsourced = await ready.prove(finding, generated(code, source=None))
    assert (unsourced.proof, unsourced.needs_repair) == (Proof.INCONCLUSIVE, False)
    assert "nothing but the model says what is right" in unsourced.reason


async def test_a_test_that_passes(ready: DockerSandbox) -> None:
    code = "from app import half\ndef test_it():\n    assert half(4) == 2\n"
    shown = await ready.prove(about("app.py", here("number // 2")), generated(code))
    assert (shown.proof, shown.reason) == (Proof.NOT_SHOWN, "passed")
    assert (shown.at_merge_base, shown.needs_repair) == (None, False)


async def test_a_test_that_passes_without_running_the_cited_code(ready: DockerSandbox) -> None:
    code = "from app import half\ndef test_it():\n    assert half(4) == 2\n"
    shown = await ready.prove(about("app.py", here("items // size")), generated(code))
    assert (shown.proof, shown.needs_repair) == (Proof.NOT_SHOWN, True)


async def test_a_test_that_fails_now_and_then(ready: DockerSandbox) -> None:
    code = "from app import coin\ndef test_it():\n    assert coin()\n"
    often = replace(ready, runs=16)  # all heads or all tails: once in 30,000 tries
    shown = await often.prove(about("app.py", here("random.random")), generated(code))
    assert (shown.proof, shown.needs_repair) == (Proof.FLAKY, False)
    assert shown.at_merge_base is None


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("from app import gone\ndef test_it():\n    assert gone()\n", "(ImportError)"),
        ("import nowhere\ndef test_it():\n    pass\n", "(ModuleNotFoundError)"),
        ("def test_it(nothing_like_it):\n    pass\n", "it broke before the test itself ran"),
        ("from app import half\ndef test_it():\n    half('a')\n", "TypeError instead of"),
        ("def test_it():\n    assert 1 == 2\n", "without running the cited code"),
        (
            "from app import half\nREADY = half(4)\ndef test_it():\n    assert 1 == 2\n",
            "without running the cited code. What runs on import",
        ),
        (
            "import app, pytest\n@pytest.fixture\ndef tidy():\n    yield\n    app.half(4)\n"
            "def test_it(tidy):\n    assert 1 == 2\n",
            "in a fixture's clean-up",
        ),
        (
            "import pytest\n@pytest.fixture(params=[1, 2])\ndef n(request):\n    return 1\n"
            "def test_it(n):\n    assert False\n",
            "(MoreThanOneTest)",
        ),
        ("import os\ndef test_it():\n    vars(os)['_exit'](0)\n", "without leaving a result"),
    ],
    ids=["name", "module", "fixture", "error", "place", "import", "cleanup", "twice", "exit"],
)
async def test_a_test_that_is_at_fault_gets_a_repair(
    ready: DockerSandbox, code: str, reason: str
) -> None:
    shown = await ready.prove(about("app.py", here("number // 2")), generated(code))
    assert (shown.proof, shown.needs_repair) == (Proof.INCONCLUSIVE, True)
    assert reason in shown.reason
    assert shown.at_merge_base is None


@pytest.mark.parametrize("line", ["def pages", '"""Every item', "items // size"])
async def test_a_def_line_and_a_docstring_stand_for_the_whole_function(
    ready: DockerSandbox, line: str
) -> None:
    finding = about("app.py", here(line))
    assert (await ready.prove(finding, generated(PAGES))).proof is Proof.REGRESSION
    # Importing the module runs the def line, and that alone must not count.
    elsewhere = "import app\ndef test_it():\n    assert app.half(4) == 3\n"
    shown = await ready.prove(finding, generated(elsewhere))
    assert (shown.proof, shown.needs_repair) == (Proof.INCONCLUSIVE, True)


async def test_the_last_line_of_a_long_call(ready: DockerSandbox) -> None:
    line = here("def double") - 3
    assert AFTER.split("\n")[line - 1] == "    )"
    code = "from app import total\ndef test_it():\n    assert total(1, 2) == 3\n"
    assert (await ready.prove(about("app.py", line), generated(code))).proof is Proof.REGRESSION


async def test_a_line_outside_any_function(ready: DockerSandbox) -> None:
    code = "import app\ndef test_it():\n    assert getattr(app, 'LIMIT', 20) == 20\n"
    shown = await ready.prove(about("app.py", here("LIMIT = 10")), generated(code))
    assert shown.proof is Proof.REGRESSION


async def test_a_new_file_is_new_code(ready: DockerSandbox) -> None:
    code = "import new\ndef test_it():\n    assert new.x == 1\n"
    shown = await ready.prove(about("new.py", 1), generated(code))
    assert shown.proof is Proof.NEW_CODE


async def test_a_file_that_is_not_python(ready: DockerSandbox) -> None:
    shown = await ready.prove(about("README.md", 1), generated(PAGES))
    assert (shown.proof, shown.needs_repair) == (Proof.INCONCLUSIVE, False)


async def test_a_property_with_a_setter(ready: DockerSandbox) -> None:
    """Both are called ``width``, and the bug is in the first."""
    code = "from app import Shelf\ndef test_it():\n    assert Shelf().width == 5\n"
    shown = await ready.prove(about("app.py", here("self.size + 1")), generated(code))
    assert shown.proof is Proof.PRE_EXISTING, shown.reason


async def test_a_new_method_in_place_of_an_inherited_one(ready: DockerSandbox) -> None:
    """The symbol is new, and what it does wrong worked before."""
    code = "from app import Basket\ndef test_it():\n    assert len(Basket([1])) == 1\n"
    shown = await ready.prove(about("app.py", here("return 0")), generated(code, source=None))
    assert shown.proof is Proof.REGRESSION, shown.reason


async def test_a_renamed_file_is_not_new_code(ready: DockerSandbox) -> None:
    """Its test can't be the same on both sides, unless it looks for either name."""
    assert ready.target.change.old_path("moved.py") == "old.py"
    code = (
        "try:\n    from moved import third\nexcept ImportError:\n    from old import third\n"
        "def test_it():\n    assert third([1, 2, 3, 4]) == 3\n"
    )
    shown = await ready.prove(about("moved.py", 2), generated(code))
    assert shown.proof is Proof.PRE_EXISTING, shown.reason


async def test_a_file_that_starts_with_an_invisible_mark(ready: DockerSandbox) -> None:
    code = "import marked\ndef test_it():\n    assert 1 == 2\n"
    shown = await ready.prove(about("marked.py", 1), generated(code))
    assert (shown.proof, shown.needs_repair) == (Proof.INCONCLUSIVE, True)

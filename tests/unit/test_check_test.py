"""Which generated tests are refused before they run, and which odd ones are fine."""

import pytest

from review_bot.models import Finding
from review_bot.proof.check_test import problem_with
from tests.repos import about, generated

CITED = about("shop/_sums.py", 3, quote="return _round_up(total)").model_copy(
    update={"symbol": "Basket._total"}
)
OK = "def test_it():\n    assert run() == 1\n"


def problem(code: str, name: str = "test_it", finding: Finding = CITED) -> str | None:
    return problem_with(generated(code, name=name), finding)


def body(*lines: str) -> str:
    return "def test_it(tmp_path, monkeypatch):\n" + "".join(f"    {line}\n" for line in lines)


@pytest.mark.parametrize(
    ("code", "why"),
    [
        ("def test_it(:\n", "isn't valid Python (SyntaxError)"),
        ("x = '\0'\n", "isn't valid Python"),
        ("x = '\ud800'\n", "isn't valid Python"),
        ("x = " + "(" * 5000 + ")" * 5000, "isn't valid Python"),
        ("x = a" + ".a" * 20_000, "isn't valid Python (RecursionError)"),
        ("x = 1\n", "it holds 0"),
        (OK + "def test_other():\n    pass\n", "it holds 2"),
        (OK + "if True:\n    def test_other():\n        pass\n", "it holds 2"),
        ("x = 1\n" * 60_000, "too long"),
        (OK + "class More(unittest.TestCase):\n    def test_b(self): ...\n", "it holds 2"),
        (OK + "class TestMore:\n    def test_other(self):\n        pass\n", "it holds 2"),
        ("class TestIt:\n    def test_it(self):\n        pass\n", "not part of a class"),
        ("async def test_it():\n    pass\n", "call asyncio.run itself"),
        ("def test_that():\n    pass\n", "another name"),
        ("import pytest\n@pytest.mark.parametrize('n', [1, 2])\ndef test_it(n): ...\n", "one case"),
        ("import pytest\n@pytest.mark.skip\n" + OK, "skip itself"),
        ("import pytest\n@pytest.mark.skipif(True, reason='')\n" + OK, "skip itself"),
        ("import pytest\n@pytest.mark.xfail(strict=True)\n" + OK, "skip itself"),
        ("from pytest import mark\n@mark.skip\n" + OK, "skip itself"),
        ("import pytest\npytestmark = pytest.mark.xfail\n" + OK, "skip itself"),
        ("import pytest\n" + body("pytest.skip('later')"), "skip itself"),
        ("import pytest\n" + body("pytest.importorskip('shop')"), "skip itself"),
        ("from pytest import skip\n" + OK, "skip itself"),
        ("import unittest\n" + body("raise unittest.SkipTest"), "skip itself"),
        ("import inspect\n" + body("assert '//' in inspect.getsource(run)"), "reads source"),
        ("from inspect import getsource\n" + OK, "reads source"),
        ("import linecache\n" + OK, "reads source"),
        (body("assert open('shop/sums.py').read()"), "reads source"),
        (body("name = 'sums.py'", "assert Path('shop', name).read_text()"), "reads source"),
        (body("where = '/work/shop'", "list(Path(where).iterdir())"), "reads source"),
        (body("assert list(Path('.').rglob('*.py'))"), "reads source"),
        (body("open(shop.__file__)"), "reads source"),
        (body("run.__code__.co_consts"), "reads source"),
        ("from shop import _helper\n" + OK, "_helper, a private name"),
        ("import shop\n" + body("shop._helper()"), "_helper, a private name"),
        ("from shop._inner import run\n" + OK, "_inner, a private name"),
        (body("monkeypatch.setattr(shop, '_helper', None)"), "_helper, a private name"),
        (body("monkeypatch.setattr('shop.sums._helper', None)"), "_helper, a private name"),
        (body("getattr(shop, '_helper')()"), "_helper, a private name"),
    ],
)
def test_refused(code: str, why: str) -> None:
    found = problem(code)
    assert found is not None
    assert why in found


@pytest.mark.parametrize(
    "code",
    [
        OK,
        body("assert run.skip == 1", "parser.skip()"),
        body(
            "(tmp_path / 'a.py').write_text('x')", "assert (tmp_path / 'a.py').read_text() == 'x'"
        ),
        body("made = tmp_path / 'a.py'", "tidy(made)", "assert open(made).read() == ''"),
        body("assert Path('data/prices.json').read_text()"),
        "from shop._sums import Basket, _round_up\n" + body("assert Basket()._total() == 1"),
        "class _Store:\n    def __init__(self):\n        self._items = []\n"
        + body("store = _Store()", "assert store._items == []"),
        "def _make():\n    return 1\n" + body("for _ in range(2):", "    _make()"),
        "import asyncio\n" + body("asyncio.run(run())"),
        body("def test_inside(): ...", "test_inside()"),
        body("run.__name__"),
        "class FakeServer:\n    def test_connection(self): ...\n" + OK,
        body("assert run()._asdict() == {'a': 1}", "run()._replace(a=2)"),
        "class Store:\n    def items(self): ...\n@pytest.fixture\ndef store(): ...\n" + OK,
    ],
)
def test_fine(code: str) -> None:
    assert problem(code) is None


def test_names_that_lead_round_in_a_circle_end() -> None:
    chain = [f"v{n} = v{n + 1} + v{n + 1}" for n in range(200)]
    assert problem(body(*chain, "v200 = v0", "open(v0)")) is None


def test_the_demo_s_own_tests_are_fine() -> None:
    from review_bot.demo import FINDINGS, recipe
    from review_bot.scripted import read_script

    for item in read_script((recipe() / FINDINGS).read_text()).findings:
        if item.test is not None:
            finding = about(item.finding.path, item.finding.line)
            assert problem_with(item.test, finding) is None


def test_a_cited_function_may_have_a_name_that_is_refused_elsewhere() -> None:
    code = "from shop import get_data\n" + OK
    assert problem(code) is not None
    assert problem(code, finding=about("shop.py", 1, quote="def get_data():")) is None

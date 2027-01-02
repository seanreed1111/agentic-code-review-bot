"""Which lines have to run before a failure says anything about the cited one."""

import pytest

from review_bot.proof.cited_code import CitedCode, Watched, cited_code, find_symbol, parse
from tests.repos import line_of

CODE = '''import os
LIMITS = {
    "a": 1,
}


@wraps(
    other,
)
def plain(
    first,
    second=2,
):
    """Does it.

    In two lines.
    """
    # a remark
    call(
        first,
        second,
    )
    try:
        risky()
    except OSError:
        pass
    return 1


class Shop:
    """Sells."""

    name = "shop"

    @property
    def price(self): return 1

    def outer(self):
        def inner():
            return 3
        return inner

    class Shelf:
        async def tidy(self):
            await nothing()


class Empty:
    size = 1


if os.name == "nt":
    def late():
        return 1
else:
    def late():
        return 2
'''
TREE = parse(CODE.split("\n"))


def at(part: str) -> int:
    return line_of(CODE, part)


@pytest.mark.parametrize(
    ("line", "symbol", "first", "last", "in_functions"),
    [
        ("LIMITS", None, "LIMITS", None, False),
        ('"a": 1', None, "LIMITS", None, False),
        ("call(", "plain", "call(", 4, True),
        ("risky()", "plain", "risky()", 1, True),
        ("except OSError", "plain", "except OSError", 2, True),
        ("return 3", "Shop.outer", "return 3", 1, True),
        ('name = "shop"', "Shop", 'name = "shop"', 1, False),
        ("def price", "Shop.price", "def price", 1, True),
        ("await nothing", "Shop.Shelf.tidy", "await nothing", 1, True),
        ("class Empty", "Empty", "class Empty", 2, False),
        ("size = 1", "Empty", "size = 1", 1, False),
        ("return 2", "late", "return 2", 1, True),
    ],
)
def test_the_smallest_statement(
    line: str, symbol: str | None, first: str, last: int | None, in_functions: bool
) -> None:
    start = at(first)
    end = start + (last or 3) - 1
    assert cited_code(TREE, at(line)) == CitedCode(symbol, Watched(((start, end),), in_functions))


@pytest.mark.parametrize(
    "line",
    ["@wraps", "other,", "def plain", "second=2", '"""Does it', "In two lines", "# a remark"],
)
def test_a_line_that_runs_on_import_or_never_stands_for_the_whole_body(line: str) -> None:
    body = Watched(((at('"""Does it'), at("class Shop") - 3),), only_in_functions=True)
    assert cited_code(TREE, at(line)) == CitedCode("plain", body)


@pytest.mark.parametrize("line", ["class Shop:", '"""Sells'])
def test_a_class_has_run_when_one_of_its_methods_has(line: str) -> None:
    whole = Watched(((at("class Shop:"), at("await nothing")),), only_in_functions=True)
    assert cited_code(TREE, at(line)) == CitedCode("Shop", whole)


@pytest.mark.parametrize(
    ("first_statement", "last_line"), [("if ready:\n        go()", 3), ("go(ready)", 2)]
)
def test_a_first_statement_that_is_no_docstring_counts_as_code(
    first_statement: str, last_line: int
) -> None:
    tree = parse(f"def start(ready):\n    {first_statement}\n    return 1".split("\n"))
    statement = Watched(((2, last_line),), only_in_functions=True)
    assert cited_code(tree, 2) == CitedCode("start", statement)


def test_an_empty_line_outside_any_function_is_the_whole_file() -> None:
    found = cited_code(TREE, 5)
    assert found == CitedCode(None, Watched(((1, at("return 2")),), only_in_functions=False))


def test_code_that_cannot_be_read_is_watched_at_the_line_itself() -> None:
    for broken in ("def (:", "x = '\0'", "x = " + "(" * 9000, "x = [" + "1," * 600_000 + "]"):
        assert parse([broken]) is None
    assert cited_code(None, 7) == CitedCode(None, Watched(((7, 7),), only_in_functions=False))


def test_the_same_symbol_in_another_version() -> None:
    assert TREE is not None
    assert find_symbol(TREE, "Shop.Shelf.tidy", only_in_functions=True) == Watched(
        ((at("await nothing"), at("await nothing")),), only_in_functions=True
    )
    line = at("return 2")  # and the same function in the other branch
    both = Watched(((line - 3, line - 3), (line, line)), only_in_functions=True)
    assert find_symbol(TREE, "late", only_in_functions=True) == both
    whole = find_symbol(TREE, "Shop", only_in_functions=False)
    assert whole == Watched(((at("class Shop:"), at("await nothing")),), only_in_functions=False)
    for gone in ("tidy", "Shop.gone", "plain.inner", "Shop.name"):
        assert find_symbol(TREE, gone, only_in_functions=True) is None


def test_a_mark_at_the_start_of_the_file_does_not_hide_its_functions() -> None:
    """Some editors on Windows write one."""
    marked = parse(("\ufeff" + CODE).split("\n"))
    assert cited_code(marked, at("risky()")).symbol == "plain"

"""Work out which lines a test has to run before its failure says anything about a finding.

One line isn't enough: a ``def`` line runs when the module is imported, and the last line of a
long statement may never be reported as run. So the plugin watches a range, worked out here.
"""

import ast
import warnings
from collections.abc import Sequence
from dataclasses import dataclass

MAX_CHARACTERS = 1_000_000  # reading a file takes hundreds of times its size in memory

type Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


@dataclass(frozen=True)
class Watched:
    lines: tuple[tuple[int, int], ...]  # first and last, more than once for a property's setter
    only_in_functions: bool  # what runs on import alone doesn't count


@dataclass(frozen=True)
class CitedCode:
    """What a line is part of. The symbol comes from the code, not from what a model says."""

    symbol: str | None  # Class.method, function or Class. None at module level
    watched: Watched


def parse(lines: Sequence[str]) -> ast.Module | None:
    """None if this Python can't read it. The code may be broken, or for a newer version."""
    text = "\n".join(lines).removeprefix("\ufeff")
    if len(text) > MAX_CHARACTERS:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            return ast.parse(text)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return None


def cited_code(tree: ast.Module | None, line: int) -> CitedCode:
    if tree is None:
        return CitedCode(None, Watched(((line, line),), only_in_functions=False))
    around = sorted(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and _first_line(node) <= line <= (node.end_lineno or node.lineno)
        ),
        key=_first_line,
    )
    if not around:
        statement = _smallest_statement(tree, line)
        return CitedCode(None, _span(statement) if statement else whole_file(_last_line(tree)))
    names = []
    for definition in around:
        names.append(definition.name)
        if not isinstance(definition, ast.ClassDef):
            break
    symbol = ".".join(names)
    inner = around[-1]
    in_function = not isinstance(inner, ast.ClassDef)
    statement = None if _is_header(inner, line) else _smallest_statement(inner, line)
    if statement is not None:
        return CitedCode(symbol, _span(statement, only_in_functions=in_function))
    return CitedCode(symbol, _whole(inner))


def find_symbol(tree: ast.Module, symbol: str, *, only_in_functions: bool) -> Watched | None:
    """The same function or class in another version of the file, or None if it's new."""
    around: list[ast.AST] = [tree]
    found: list[Definition] = []
    for name in symbol.split("."):
        found = [each for node in around for each in _definitions_in(node) if each.name == name]
        around = [*found]
    if not found:
        return None
    watched = [_whole(each) for each in found]
    return Watched(
        tuple(lines for each in watched for lines in each.lines),
        only_in_functions and all(each.only_in_functions for each in watched),
    )


def whole_file(last: int) -> Watched:
    return Watched(((1, max(last, 1)),), only_in_functions=False)


def _definitions_in(node: ast.AST) -> list[Definition]:
    """Also those under an ``if`` or a ``try``, but not those inside another definition."""
    found: list[Definition] = []
    waiting = [node]
    while waiting:
        for child in ast.iter_child_nodes(waiting.pop()):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                found.append(child)
            else:
                waiting.append(child)
    return sorted(found, key=_first_line)


def _first_line(node: Definition) -> int:
    return min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])


def _last_line(node: ast.AST) -> int:
    return max((getattr(each, "end_lineno", None) or 1 for each in ast.walk(node)), default=1)


def _is_header(node: Definition, line: int) -> bool:
    """A decorator, the ``def`` or ``class`` itself, or the docstring."""
    first = node.body[0]
    is_docstring = (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    )
    return line < first.lineno or (is_docstring and line <= (first.end_lineno or first.lineno))


def _smallest_statement(around: ast.AST, line: int) -> ast.stmt | ast.ExceptHandler | None:
    """An ``except`` line counts as one: reaching the ``try`` doesn't mean that it ran."""
    holding = [
        node
        for node in ast.walk(around)
        if isinstance(node, ast.stmt | ast.ExceptHandler)
        and node is not around
        and node.lineno <= line <= (node.end_lineno or node.lineno)
    ]
    return min(
        holding, key=lambda node: (node.end_lineno or node.lineno) - node.lineno, default=None
    )


def _span(node: ast.stmt | ast.ExceptHandler, *, only_in_functions: bool = False) -> Watched:
    return Watched(((node.lineno, node.end_lineno or node.lineno),), only_in_functions)


def _whole(node: Definition) -> Watched:
    """A function's body, or a class. A class has run only if one of its methods has."""
    last = node.end_lineno or node.lineno
    if not isinstance(node, ast.ClassDef):
        return Watched(((node.body[0].lineno, last),), only_in_functions=True)
    has_methods = any(
        isinstance(each, ast.FunctionDef | ast.AsyncFunctionDef) for each in ast.walk(node)
    )
    return Watched(((_first_line(node), last),), has_methods)

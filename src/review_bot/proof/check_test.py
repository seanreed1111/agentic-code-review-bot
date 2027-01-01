"""Read a generated test before it runs, and say why it can't be used.

This keeps an honest mistake from counting as proof, like a test that reads the source text
instead of running it. It isn't what keeps the code locked in: the container is.
"""

import ast
import warnings
from collections.abc import Iterator

from review_bot.models import Finding, ProofTest

READS_CODE = {
    *("getsource", "getsourcelines", "getsourcefile", "findsource", "getcomments", "getfile"),
    *("getabsfile", "get_source", "get_data", "linecache", "__file__", "__code__", "__cached__"),
}
READS_A_FILE = {"open", "read_text", "read_bytes", "readlines", "glob", "rglob", "iterdir"}
SKIPS = {
    *("skipif", "xfail", "importorskip", "SkipTest", "skipIf", "skipUnless", "skipTest"),
    "expectedFailure",
}
TAKES_A_NAME = {"getattr", "setattr", "delattr", "hasattr", "patch", "object", "import_module"}
NAMEDTUPLE = {"_asdict", "_fields", "_field_defaults", "_make", "_replace"}
MAX_CHARACTERS = 100_000
TEMPORARY = {"tmp_path", "tmp_path_factory", "tmpdir", "tmpdir_factory"}


def problem_with(test: ProofTest, finding: Finding) -> str | None:
    """Why this test may not run, or None if it may."""
    if len(test.code) > MAX_CHARACTERS:
        return "the test is too long"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            tree = ast.parse(test.code)
        except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
            return f"the test isn't valid Python ({type(error).__name__})"
    tests = [node for node in _top_level(tree) if node.name.startswith("test")]
    if len(tests) != 1:
        return f"the test file has to hold one test, and it holds {len(tests)}"
    if tests[0] not in _top_level(tree, with_classes=False):
        return "the test has to be a function of its own, not part of a class"
    if isinstance(tests[0], ast.AsyncFunctionDef):
        return "the test is async, and has to call asyncio.run itself"
    if tests[0].name != test.test_name:
        return "the test has another name than the one given with it"
    nodes = list(ast.walk(tree))
    names = [name for node in nodes for name in _names(node)]
    if "parametrize" in names:
        return "the test has to be one case, and it is parametrized"
    if SKIPS.intersection(names) or any(map(_is_skip, nodes)):
        return "the test can skip itself or expect its own failure"
    cited = _cited_names(finding)
    if READS_CODE.intersection(names) - cited or _reads_a_source_file(tree):
        return "the test reads source code instead of running it"
    private = _private_names(tree, names) - cited - NAMEDTUPLE
    if private:
        return f"the test uses {min(private)}, a private name that the finding doesn't cite"
    return None


type Function = ast.FunctionDef | ast.AsyncFunctionDef


def _top_level(tree: ast.Module, *, with_classes: bool = True) -> list[Function]:
    """Functions that pytest would collect: also under an ``if``, but not inside a function."""
    found: list[Function] = []
    waiting: list[ast.AST] = [tree]
    while waiting:
        for child in ast.iter_child_nodes(waiting.pop()):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                found.append(child)
            elif not isinstance(child, ast.ClassDef) or (with_classes and _holds_tests(child)):
                waiting.append(child)
    return found


def _holds_tests(node: ast.ClassDef) -> bool:
    """Whether pytest looks into this class."""
    return node.name.startswith("Test") or any(
        _last_name(base).endswith("TestCase") for base in node.bases
    )


def _names(node: ast.AST) -> Iterator[str]:
    """What a piece of code refers to: a name, an attribute, an import, or a name as a string."""
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, ast.Attribute):
        yield node.attr
    elif isinstance(node, ast.alias):
        yield from node.name.split(".")
    elif isinstance(node, ast.ImportFrom) and node.module:
        yield from node.module.split(".")
    elif isinstance(node, ast.Call) and _last_name(node.func) in TAKES_A_NAME:
        for argument in node.args:
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                yield from argument.value.split(".")


def _last_name(node: ast.AST) -> str:
    """``read_text`` in ``Path(name).read_text``."""
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _first_name(node: ast.AST) -> str:
    """``pytest`` in ``pytest.mark.skip``."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def _is_skip(node: ast.AST) -> bool:
    """``skip`` alone is a common word, so only pytest's and unittest's count."""
    if isinstance(node, ast.Attribute) and node.attr == "skip":
        return _first_name(node) in {"pytest", "unittest", "mark"}
    return isinstance(node, ast.ImportFrom) and any(name.name == "skip" for name in node.names)


def _reads_a_source_file(tree: ast.Module) -> bool:
    """A .py file that the test made itself, in a temporary folder, is fine to read."""
    values: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    values.setdefault(target.id, []).append(node.value)
    return any(
        _names_a_source_file(node, values)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _last_name(node.func) in READS_A_FILE
    )


def _names_a_source_file(call: ast.Call, values: dict[str, list[ast.expr]]) -> bool:
    """Look at what is read, and at what the names in it were set to."""
    texts: list[str] = []
    names: set[str] = set()
    waiting: list[ast.AST] = [call]
    while waiting:
        for node in ast.walk(waiting.pop()):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                texts.append(node.value)
            elif isinstance(node, ast.Name) and node.id not in names:
                names.add(node.id)
                waiting += values.get(node.id, ())
    is_source = any(text.endswith((".py", ".pyi")) or text.startswith("/work") for text in texts)
    return is_source and not TEMPORARY.intersection(names)


def _is_private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__") and name.strip("_") != ""


def _private_names(tree: ast.Module, names: list[str]) -> set[str]:
    """Private names that the test uses and doesn't define itself."""
    own: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            own.add(node.name)
        elif isinstance(node, ast.arg):
            own.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            own.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            if isinstance(node.value, ast.Name) and node.value.id == "self":
                own.add(node.attr)
        elif isinstance(node, ast.alias) and node.asname:
            own.add(node.asname)
    return {name for name in names if _is_private(name)} - own


def _cited_names(finding: Finding) -> set[str]:
    """The symbol, the file's own path, and every name in a cited line."""
    text = [finding.path, finding.symbol or "", *(item.quote for item in finding.evidence)]
    separated = "".join(c if c.isalnum() or c == "_" else " " for c in " ".join(text))
    return set(separated.split())

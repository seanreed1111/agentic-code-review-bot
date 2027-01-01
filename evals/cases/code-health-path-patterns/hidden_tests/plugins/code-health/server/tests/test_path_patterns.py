"""From claude-plugins-for-python-devs at d01b0a1, plugins/code-health/server/tests/test_globs.py."""

import pytest

from codehealth.globs import matches


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("src/a.py", "src/[ab].py", True),
        ("src/c.py", "src/[!ab].py", True),
        ("src/x7.py", "src/x[0-9].py", True),
    ],
)
def test_matches(path: str, pattern: str, expected: bool):
    assert matches(path, pattern) is expected

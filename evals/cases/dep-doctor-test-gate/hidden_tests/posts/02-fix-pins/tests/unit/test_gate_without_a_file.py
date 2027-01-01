"""From claude-agent-sdk-walkthrough at 636a611, posts/02-fix-pins/tests/unit/test_gate.py."""

from pathlib import Path

import pytest

from dep_doctor.checks import CheckLog
from dep_doctor.gate import Gate
from tests.fakes import FakeChecks

pytestmark = pytest.mark.anyio


async def test_a_missing_file_counts_as_failing(tmp_path: Path) -> None:
    gate = Gate(tmp_path, FakeChecks(), CheckLog())
    assert not (await gate.check()).ok

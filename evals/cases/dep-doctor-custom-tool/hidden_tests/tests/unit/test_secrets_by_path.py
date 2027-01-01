"""Written for this case."""

from pathlib import Path

import pytest

from dep_doctor.permissions import path_policy


@pytest.mark.parametrize("name", [".env.local", "config/.env.production"])
def test_a_secret_file_is_refused_by_its_full_path(tmp_path: Path, name: str) -> None:
    assert path_policy(tmp_path, "Read", {"file_path": str(tmp_path / name)}) is not None

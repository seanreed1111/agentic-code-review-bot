"""From claude-agent-sdk-walkthrough at c3e555a, tests/unit/test_permissions.py."""

from pathlib import Path

from dep_doctor.permissions import path_policy


def test_a_link_to_a_secret_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("TOKEN=FAKEFAKEFAKE\n")
    (tmp_path / "notes.txt").symlink_to(tmp_path / ".env")
    assert path_policy(tmp_path, "Read", {"file_path": "notes.txt"}) is not None

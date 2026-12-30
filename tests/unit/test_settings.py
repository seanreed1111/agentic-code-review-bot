from pathlib import Path

import pytest
from pydantic import ValidationError

from review_bot.settings import Settings


def test_paid_calls_are_off_by_default() -> None:
    assert Settings.model_fields["allows_paid_calls"].default is False


def test_the_only_settings_file_is_in_the_home_folder() -> None:
    assert Settings.model_config.get("env_file") == "~/.config/review-bot/env"


def test_a_dotenv_file_in_the_current_folder_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = Settings()
    # The opposite of whatever this machine uses, so reading the file can't go unnoticed.
    opposite = str(not before.allows_paid_calls).lower()
    (tmp_path / ".env").write_text(f"REVIEW_BOT_ALLOWS_PAID_CALLS={opposite}\n")
    monkeypatch.chdir(tmp_path)
    assert Settings() == before
    # The file itself is fine: it would have counted if anything had read it.
    assert Settings(_env_file=".env") != before


def test_ignores_variables_without_the_prefix(tmp_path: Path) -> None:
    env_file = tmp_path / "env"
    env_file.write_text("ALLOWS_PAID_CALLS=maybe\nANTHROPIC_API_KEY=sk-ant-api03-FAKEFAKEFAKE\n")
    assert "FAKEFAKEFAKE" not in repr(Settings(_env_file=env_file))


def test_refuses_a_value_that_is_neither_true_nor_false() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"allows_paid_calls": "maybe"})

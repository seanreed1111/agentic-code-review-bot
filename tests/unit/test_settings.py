"""Settings are read in a child process with an environment of its own, so what is exported on
this machine can't change a result."""

import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest
from pydantic import ValidationError

from review_bot.settings import Settings

PRINT_SETTINGS = (
    "from review_bot.settings import Settings; "
    "print(Settings().model_dump_json(include={'allows_paid_calls'}))"
)
OFF = '{"allows_paid_calls":false}\n'
ON = '{"allows_paid_calls":true}\n'


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "home" / ".config" / "review-bot").mkdir(parents=True)
    return tmp_path / "home"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "project").mkdir()
    return tmp_path / "project"


def read_settings(home: Path, folder: Path, **variables: str) -> str:
    done = subprocess.run(
        [sys.executable, "-c", PRINT_SETTINGS],
        cwd=folder,
        env={"HOME": str(home), **variables},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return done.stdout


def test_paid_calls_are_off_by_default(home: Path, project: Path) -> None:
    assert read_settings(home, project) == OFF


def test_a_dotenv_file_in_the_current_folder_changes_nothing(home: Path, project: Path) -> None:
    text = "REVIEW_BOT_ALLOWS_PAID_CALLS=true\n"
    (project / ".env").write_text(text)
    assert read_settings(home, project) == OFF
    # The same text counts in the one file that is read, so the check above means something.
    (home / ".config" / "review-bot" / "env").write_text(text)
    assert read_settings(home, project) == ON


def test_an_environment_variable_wins_over_the_settings_file(home: Path, project: Path) -> None:
    (home / ".config" / "review-bot" / "env").write_text("REVIEW_BOT_ALLOWS_PAID_CALLS=true\n")
    assert read_settings(home, project, REVIEW_BOT_ALLOWS_PAID_CALLS="false") == OFF


def test_ignores_variables_without_the_prefix(home: Path, project: Path) -> None:
    key = "sk-ant-api03-FAKEFAKEFAKE"
    assert read_settings(home, project, ALLOWS_PAID_CALLS="true", ANTHROPIC_API_KEY=key) == OFF


def test_refuses_a_value_that_is_neither_true_nor_false() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"allows_paid_calls": "maybe"})


def test_defaults_of_a_review(home: Path, project: Path) -> None:
    script = (
        "from review_bot.settings import Settings; s = Settings(); "
        "print(s.inline_comment_cap, s.runs_dir)"
    )
    run = partial(subprocess.run, cwd=project, capture_output=True, text=True, check=True)
    command = [sys.executable, "-c", script]
    assert (
        run(command, env={"HOME": str(home)}).stdout == f"5 {home}/.local/state/review-bot/runs\n"
    )
    changed = {"REVIEW_BOT_INLINE_COMMENT_CAP": "2", "REVIEW_BOT_RUNS_DIR": "~/reviews"}
    assert run(command, env={"HOME": str(home), **changed}).stdout == f"2 {home}/reviews\n"


def test_refuses_an_inline_limit_below_zero() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"inline_comment_cap": -1})


def test_defaults_of_the_proofs() -> None:
    settings = Settings.model_validate({})
    assert (settings.proof_timeout_seconds, settings.proof_runs) == (60, 3)
    for name in ("proof_timeout_seconds", "proof_runs"):
        with pytest.raises(ValidationError):
            Settings.model_validate({name: 0})

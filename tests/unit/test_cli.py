import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path

import pytest

from review_bot import __version__
from review_bot.cli import main


def run_review_bot(home: Path, folder: Path, **variables: str) -> subprocess.CompletedProcess[str]:
    """Run the command as a shell would, with nothing from this machine's own settings."""
    return subprocess.run(
        [sys.executable, "-m", "review_bot.cli"],
        cwd=folder,
        env={"HOME": str(home), **variables},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "home" / ".config" / "review-bot").mkdir(parents=True)
    return tmp_path / "home"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "project").mkdir()
    return tmp_path / "project"


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["--version"])
    assert stopped.value.code == 0
    assert capsys.readouterr().out == f"review-bot {__version__}\n"


def test_the_review_bot_command_is_installed() -> None:
    (command,) = entry_points(group="console_scripts", name="review-bot")
    assert command.load() is main


def test_no_command_prints_help(home: Path, project: Path) -> None:
    done = run_review_bot(home, project)
    assert done.returncode == 0
    assert done.stdout.startswith("usage: review-bot")


def test_a_bad_dotenv_file_in_the_current_folder_is_not_even_read(
    home: Path, project: Path
) -> None:
    (project / ".env").write_text("REVIEW_BOT_ALLOWS_PAID_CALLS=maybe\n")
    assert run_review_bot(home, project).returncode == 0


def test_a_bad_value_in_the_settings_file_stops_at_start_up_without_showing_it(
    home: Path, project: Path
) -> None:
    settings_file = home / ".config" / "review-bot" / "env"
    settings_file.write_text("REVIEW_BOT_ALLOWS_PAID_CALLS=FAKEFAKEFAKE-pasted-key\n")
    done = run_review_bot(home, project)
    assert done.returncode == 2
    assert "REVIEW_BOT_ALLOWS_PAID_CALLS" in done.stderr
    assert "FAKEFAKEFAKE" not in done.stdout + done.stderr


def test_an_environment_variable_wins_over_the_settings_file(home: Path, project: Path) -> None:
    (home / ".config" / "review-bot" / "env").write_text("REVIEW_BOT_ALLOWS_PAID_CALLS=maybe\n")
    done = run_review_bot(home, project, REVIEW_BOT_ALLOWS_PAID_CALLS="false")
    assert done.returncode == 0

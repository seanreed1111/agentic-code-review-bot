import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path

import pytest

from review_bot import __version__
from review_bot.cli import main
from review_bot.models import FindingDraft, Impact, Reach, Verdict
from review_bot.scripted import Script, ScriptedFinding
from tests.repos import answer, cite, commit, draft, new_repo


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


def review(
    home: Path, folder: Path, *arguments: str, **variables: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "review_bot.cli", "review", *arguments],
        cwd=folder,
        env={"HOME": str(home), "PATH": "/usr/local/bin:/usr/bin:/bin", **variables},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.fixture
async def repo(project: Path) -> Path:
    made = await new_repo(project, {"app.py": "x = 1\n"})
    await commit(made, {"app.py": "x = 2\n"}, branch="pr")
    return project


def write_findings(folder: Path, *drafts: FindingDraft) -> str:
    script = Script(findings=tuple(ScriptedFinding(finding=item) for item in drafts))
    path = folder / "findings.json"
    path.write_text(script.model_dump_json())
    return str(path)


def test_a_review_without_findings(home: Path, repo: Path, tmp_path: Path) -> None:
    findings = write_findings(tmp_path)
    done = review(home, repo, "--base", "main", "--head", "pr", "--findings", findings)
    assert (done.returncode, done.stdout.split("\n")[0]) == (
        0,
        "**0 critical, 0 inline, 0 in the digest, 0 held back.**",
    )


def test_a_finding_without_a_second_check_makes_it_unfinished(
    home: Path, repo: Path, tmp_path: Path
) -> None:
    findings = write_findings(tmp_path, draft(cite("app.py", 1, "x = 2")))
    done = review(home, repo, "--base", "main", "--head", "pr", "--findings", findings)
    assert done.returncode == 1
    assert "f1: the file holds no second check for it" in done.stdout


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"--base": "nope"}, "there is no commit called 'nope' here"),
        ({"--findings": "gone.json"}, "No such file"),
        ({"--findings": "app.py"}, "the findings file can't be used"),
    ],
)
def test_what_stops_a_review_from_starting(
    home: Path, repo: Path, tmp_path: Path, changes: dict[str, str], message: str
) -> None:
    options = {"--base": "main", "--head": "pr", "--findings": write_findings(tmp_path)} | changes
    done = review(home, repo, *(part for option in options.items() for part in option))
    assert (done.returncode, done.stdout) == (2, "")
    assert message in done.stderr
    assert "Traceback" not in done.stderr


def test_outside_a_git_repository(home: Path, project: Path, tmp_path: Path) -> None:
    findings = write_findings(tmp_path)
    done = review(home, project, "--base", "main", "--head", "pr", "--findings", findings)
    assert done.returncode == 2
    assert "not a git repository" in done.stderr


def test_the_inline_limit_comes_from_the_settings(home: Path, repo: Path, tmp_path: Path) -> None:
    line = cite("app.py", 1, "x = 2")
    script = Script(
        findings=(
            ScriptedFinding(
                finding=draft(line),
                verification=answer(Verdict.UPHELD, Impact.WRONG_RESULT, Reach.NORMAL_USE, line),
            ),
        )
    )
    findings = tmp_path / "findings.json"
    findings.write_text(script.model_dump_json())
    options = ("--base", "main", "--head", "pr", "--findings", str(findings))
    assert "1 inline, 0 in the digest" in review(home, repo, *options).stdout
    limited = review(home, repo, *options, REVIEW_BOT_INLINE_COMMENT_CAP="0")
    assert "0 inline, 1 in the digest" in limited.stdout


def test_a_terminal_that_is_not_utf_8_still_gets_the_report(
    home: Path, repo: Path, tmp_path: Path
) -> None:
    findings = write_findings(tmp_path, draft(cite("app.py", 1, "x = 2"), claim="café"))
    options = ("--base", "main", "--head", "pr", "--findings", findings)
    done = review(home, repo, *options, PYTHONIOENCODING="ascii")
    assert (done.returncode, done.stderr.count("Traceback")) == (1, 0)
    assert "caf\\xe9" in done.stdout

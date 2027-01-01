"""`review-bot eval`, with a source repo on this disk in place of GitHub, and without Docker."""

import asyncio
from collections.abc import AsyncGenerator, Sequence
from functools import partial
from pathlib import Path

import pytest

from review_bot import cli
from review_bot.evaluation.build import Builder
from review_bot.evaluation.cases import Case
from review_bot.evaluation.check import Checked
from tests.sources import about, source_repo, write_case


@pytest.fixture
def cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Two cases, and a command that finds them and their source."""
    source = asyncio.run(source_repo(tmp_path / "github"))
    folder = tmp_path / "cases"
    write_case(folder / "real", about(source.fix))
    clean = about(source.fix, kind="clean", expected="")
    write_case(folder / "harmless", clean, patches={}, hidden={})
    monkeypatch.setattr(cli, "cases_folder", lambda: folder)
    monkeypatch.setattr(cli, "Builder", partial(Builder, sources=f"file://{source.folder}/"))
    return folder


def problems(monkeypatch: pytest.MonkeyPatch, **found: tuple[str, ...]) -> None:
    """Answer in place of the containers: these problems for these cases."""

    async def check_cases(cases: Sequence[Case], *_: object, **__: object) -> AsyncGenerator:
        for case in cases:
            wrong = found.get(case.name, ())
            yield Checked(
                case, wrong, tests=int(case.has_bug), log="\x1b[31mred\nnext" if wrong else ""
            )

    monkeypatch.setattr(cli, "check_cases", check_cases)


def test_build(cases: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    to = tmp_path / "new" / "built"
    assert cli.main(["eval", "build", "--to", str(to)]) == 0
    assert capsys.readouterr().out == "harmless: built\nreal: built\n"
    assert "prices[1:]" in (to / "real" / "shop.py").read_text()
    assert sorted(path.name for path in to.iterdir()) == ["harmless", "real"]


def test_build_wants_a_new_folder(
    cases: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "notes.txt").write_text("keep")
    assert cli.main(["eval", "build", "--to", str(tmp_path / "mine")]) == 2
    assert "File exists" in capsys.readouterr().err
    assert [path.name for path in (tmp_path / "mine").iterdir()] == ["notes.txt"]


def test_one_case_by_name(cases: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    to = str(tmp_path / "built")
    assert cli.main(["eval", "build", "--to", to, "--case", "real"]) == 0
    assert capsys.readouterr().out == "real: built\n"
    assert cli.main(["eval", "check", "--case", "rael"]) == 2
    assert capsys.readouterr().err == "review-bot: there is no case called rael\n"


def test_check_counts_each_kind(
    cases: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    problems(monkeypatch)
    assert cli.main(["eval", "check"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "ok       harmless  (tune, no bug)",
        "ok       real  (tune, high), caught by 1 hidden test",
        "",
        "real bug: 1 of 1 can be used",
        "clean: 1 of 1 can be used",
    ]


def test_check_says_what_is_wrong_and_shows_the_log_as_text(
    cases: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    problems(monkeypatch, real=("t has passed on the change",))
    assert cli.main(["eval", "check"]) == 1
    printed = capsys.readouterr().out
    assert "PROBLEM  real  (tune, high)\n    t has passed on the change\n" in printed
    assert "real bug: 0 of 1 can be used" in printed
    assert "\x1b" not in printed
    assert "    | next\n" in printed


def test_check_fails_when_the_halves_share_a_bug(
    cases: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (cases / "harmless" / "case.toml").read_text()
    (cases / "harmless" / "case.toml").write_text(text.replace('"tune"', '"held_back"'))
    problems(monkeypatch)
    assert cli.main(["eval", "check"]) == 1
    assert "is in the other half too" in capsys.readouterr().out

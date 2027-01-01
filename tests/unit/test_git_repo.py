"""The change is read from real git repositories, odd ones included."""

import os
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from review_bot.demo import IDENTITY
from review_bot.repo.diff import Change, FileChange
from review_bot.repo.git_repo import GitError, GitRepo
from tests.repos import Files, commit, new_repo, reader


async def change(folder: Path, before: Files, after: Files) -> Change:
    repo = await new_repo(folder, before)
    head = await commit(repo, after, branch="pr")
    return await repo.change(await repo.merge_base(await repo.commit("main"), head), head)


async def one_file(folder: Path, before: Files, after: Files) -> FileChange:
    (file,) = (await change(folder, before, after)).files
    return file


async def test_changed_lines_on_both_sides(tmp_path: Path) -> None:
    file = await one_file(tmp_path, {"app.py": "a\nb\nc\nd\n"}, {"app.py": "a\nB\nc\nd\ne\n"})
    assert (file.path, file.old_path) == ("app.py", "app.py")
    assert (file.added, file.removed) == ({2, 5}, {2})
    assert file.patch.startswith("--- a/app.py\n+++ b/app.py\n@@ -1,4 +1,5 @@")


@pytest.mark.parametrize("name", ["my file.py", "café.py", 'quo"te.py', "tab\there.py", "-x.py"])
async def test_odd_file_names(tmp_path: Path, name: str) -> None:
    repo = await new_repo(tmp_path, {name: "a\n"})
    await commit(repo, {name: "b\n"}, branch="pr")
    code = await reader(repo)
    (file,) = (await repo.change(code.commits["base"], code.commits["head"])).files
    assert (file.path, file.added) == (name, {1})
    assert await code.read_lines("head", name) == ("b",)


async def test_a_line_break_in_a_file_name_cannot_fake_a_header(tmp_path: Path) -> None:
    file = await one_file(tmp_path, {}, {"a\n+++ b/other.py": "x\n"})
    assert file.patch.count("\n+++ ") == 1


async def test_a_renamed_file_is_followed(tmp_path: Path) -> None:
    text = "".join(f"line {n}\n" for n in range(20))
    both = await change(
        tmp_path, {"old.py": text}, {"old.py": None, "new.py": text.replace("line 3\n", "x\n")}
    )
    (file,) = both.files
    assert (file.old_path, file.path, file.added, file.removed) == ("old.py", "new.py", {4}, {4})
    assert both.touches("base", "old.py", 4)
    assert both.touches("head", "new.py", 4)
    assert not both.touches("base", "new.py", 4)


async def test_a_deleted_and_a_new_file(tmp_path: Path) -> None:
    both = await change(
        tmp_path, {"old.py": "a\nb\n"}, {"old.py": None, "new.py": "one\ntwo\nthree"}
    )
    new, old = both.files
    assert (new.path, new.old_path, new.added) == ("new.py", None, {1, 2, 3})
    assert (old.path, old.is_deleted, old.removed) == ("old.py", True, {1, 2})
    assert not both.touches("head", "old.py", 1)


async def test_what_is_not_reviewed_is_listed_with_the_reason(tmp_path: Path) -> None:
    long = "".join(f"{n}\n" for n in range(2001))
    repo = await new_repo(tmp_path, {"app.py": "a\n"})
    (tmp_path / "link.py").symlink_to("/etc/passwd")
    after: Files = {
        "logo.png": b"\x89PNG\0\0",
        "uv.lock": "a\n",
        "api_pb2.py": "a\n",
        "vendor/lib.py": "a\n",
        "long.py": long,
        "just_short_enough.py": long.removeprefix("0\n"),
        "vendor.py": "a\n",
    }
    head = await commit(repo, after, branch="pr")
    both = await repo.change(await repo.commit("main"), head)
    assert {file.path: file.reason for file in both.skipped} == {
        "link.py": "link or submodule",
        "logo.png": "binary file",
        "uv.lock": "lockfile",
        "api_pb2.py": "generated file",
        "vendor/lib.py": "vendored code",
        "long.py": "more than 2,000 changed lines",
    }
    assert [file.path for file in both.reviewed] == ["just_short_enough.py", "vendor.py"]
    assert "uv.lock" not in both.patch
    assert await (await reader(repo)).read_lines("head", "link.py") is None


@pytest.mark.parametrize("rule", ["* -diff", "* diff=quiet", "* binary", "*.py -diff"])
async def test_gitattributes_cannot_hide_a_change(tmp_path: Path, rule: str) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n", ".gitattributes": f"{rule}\n"})
    await repo.run("config", "diff.quiet.textconv", "echo same; true")
    await repo.run("config", "diff.quiet.command", "true")
    head = await commit(repo, {"app.py": "b\n"}, branch="pr")
    (file,) = (await repo.change(await repo.commit("main"), head)).files
    assert (file.skipped, file.added, file.removed) == (None, {1}, {1})


async def test_git_settings_cannot_empty_a_change(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n", "sub/b.py": "a\n"})
    head = await commit(repo, {"app.py": "b\n"}, branch="pr")
    for name, value in {"relative": "true", "orderFile": "gone", "noprefix": "true"}.items():
        await repo.run("config", f"diff.{name}", value)
    inside = GitRepo(tmp_path / "sub")
    (file,) = (await inside.change(await repo.commit("main"), head)).files
    assert (file.path, file.added) == ("app.py", {1})
    assert await inside.name() == tmp_path.name


async def test_files_named_like_commits_cannot_stop_a_review(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n"})
    base = await repo.commit("main")
    blob = (await repo.files(base))["app.py"]
    assert blob is not None
    head = await commit(repo, {base: "", blob: "", "app.py": "b\n"}, branch="pr")
    assert len((await repo.change(base, head)).files) == 3


async def test_a_file_that_stops_being_binary_is_still_listed_as_binary(tmp_path: Path) -> None:
    file = await one_file(tmp_path, {"data": b"\0"}, {"data": "a\n"})
    assert file.skipped == "binary file"


async def test_a_change_of_mode_is_shown(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n"})
    await repo.run("switch", "--quiet", "--create", "pr")
    await repo.run("update-index", "--chmod=+x", "app.py")
    await repo.run(*IDENTITY, "commit", "--quiet", "--message", "mode")
    (file,) = (await repo.change(await repo.commit("main"), await repo.commit("pr"))).files
    assert file.patch == "mode 100644 became 100755\n--- a/app.py\n+++ b/app.py\n"


async def test_names_that_are_not_utf_8_stay_apart(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {})
    for byte in (b"\xfe", b"\xff"):
        path = os.fsencode(tmp_path) + b"/" + byte + b".py"
        with open(path, "w") as file:  # noqa: ASYNC230
            file.write("a\n")
    head = await commit(repo, {}, branch="pr")
    names = [file.path for file in (await repo.change(await repo.commit("main"), head)).files]
    assert names == ["\\xfe.py", "\\xff.py"]


async def test_a_tag_cannot_stand_in_for_a_branch(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n"})
    main = await repo.commit("main")
    await commit(repo, {"app.py": "b\n"}, branch="pr")
    await repo.run("tag", "main", "pr")
    with pytest.raises(GitError, match="both a branch and a tag"):
        await repo.commit("main")
    assert await repo.commit("refs/heads/main") == main


async def test_code_that_looks_like_a_diff_is_still_code(tmp_path: Path) -> None:
    fake = "@@ -90,2 +90,2 @@\n-- sql comment\n++ more\n\\ No newline\n"
    file = await one_file(tmp_path, {"app.py": f"a\n{fake}b\n"}, {"app.py": f"A\n{fake}{fake}b\n"})
    assert (file.added, file.removed) == ({1, 2, 3, 4, 5}, {1})


async def test_line_numbers_follow_git_and_not_python(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": ""})
    await commit(repo, {"app.py": "a\x0cb\u2028c\r\nd\x85\n\nlast"}, branch="pr")
    lines = await (await reader(repo)).read_lines("head", "app.py")
    assert lines == ("a\x0cb\u2028c", "d\x85", "", "last")


texts = st.lists(st.sampled_from(["a", "b", "", "-x", "+y", "@@ -1 +1 @@", "\\ z"]), max_size=12)


@settings(max_examples=30, deadline=None)
@given(before=texts, after=texts, ends=st.booleans())
async def test_taking_out_the_changed_lines_leaves_the_same_text(
    tmp_path_factory: pytest.TempPathFactory, before: list[str], after: list[str], ends: bool
) -> None:
    def text(lines: list[str]) -> str:
        return "\n".join(lines) + ("\n" if ends and lines else "")

    repo = await new_repo(tmp_path_factory.mktemp("repo"), {"app.py": text(before)})
    await commit(repo, {"app.py": text(after)}, branch="pr")
    code = await reader(repo)
    both = await repo.change(code.commits["base"], code.commits["head"])
    old = await code.read_lines("base", "app.py") or ()
    new = await code.read_lines("head", "app.py") or ()
    added = both.files[0].added if both.files else frozenset()
    removed = both.files[0].removed if both.files else frozenset()
    kept_old = [line for n, line in enumerate(old, 1) if n not in removed]
    kept_new = [line for n, line in enumerate(new, 1) if n not in added]
    assert kept_old == kept_new


async def test_the_change_starts_where_the_branch_left_main(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n"})
    start = await repo.commit("main")
    head = await commit(repo, {"new.py": "a\n"}, branch="pr")
    await repo.run("switch", "--quiet", "main")
    main = await commit(repo, {"later.py": "a\n"})
    assert await repo.merge_base(main, head) == start


async def test_uncommitted_edits_are_not_read(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n"})
    await commit(repo, {}, branch="pr")
    (tmp_path / "app.py").write_text("edited\n")
    assert await (await reader(repo)).read_lines("head", "app.py") == ("a",)


async def test_works_from_a_folder_inside_the_repo(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n", "sub/b.py": "b\n"})
    await commit(repo, {"app.py": "c\n"}, branch="pr")
    code = await reader(GitRepo(tmp_path / "sub"))
    assert await code.read_lines("head", "app.py") == ("c",)
    (file,) = (await code.repo.change(code.commits["base"], code.commits["head"])).files
    assert file.path == "app.py"


@pytest.mark.parametrize("ref", ["nope", "--help", "-q", "", "HEAD:app.py", "^main"])
async def test_a_ref_that_is_not_a_commit_is_refused(tmp_path: Path, ref: str) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n"})
    with pytest.raises(GitError, match=r"no commit called|isn't the name of one commit"):
        await repo.commit(ref)


async def test_branches_without_a_shared_start_are_refused(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, {"app.py": "a\n"})
    main = await repo.commit("main")
    await repo.run("switch", "--quiet", "--orphan", "other")
    with pytest.raises(GitError, match="no commit in common"):
        await repo.merge_base(main, await commit(repo, {"b.py": "b\n"}))

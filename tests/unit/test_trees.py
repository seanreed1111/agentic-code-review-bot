import os
import stat
from pathlib import Path

import pytest

from review_bot.demo import IDENTITY
from review_bot.proof import trees
from review_bot.repo.git_repo import GitError, GitRepo
from tests.repos import commit, new_repo


async def test_a_commit_is_written_as_it_is(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    repo = await new_repo(tmp_path / "repo", {"a b/ü.py": "x = 1\r\n", "run.sh": "#!/bin/sh\n"})
    (repo.folder / "empty").touch()
    await repo.run("update-index", "--chmod=+x", "run.sh")
    (repo.folder / "link").symlink_to("/etc/passwd")
    (repo.folder / "broken").symlink_to("nowhere")
    head = await commit(repo, {"bytes": b"\0\xff\n\n"})
    (repo.folder / "a b" / "ü.py").write_text("an edit that isn't committed")

    await trees.export(repo, head, tmp_path / "out")
    out = tmp_path / "out"
    assert (out / "a b" / "ü.py").read_bytes() == b"x = 1\r\n"
    assert (out / "bytes").read_bytes() == b"\0\xff\n\n"
    assert (out / "empty").read_bytes() == b""
    assert os.readlink(out / "link") == "/etc/passwd"
    assert os.readlink(out / "broken") == "nowhere"
    modes = {name: stat.S_IMODE((out / name).stat().st_mode) for name in ("run.sh", "bytes")}
    assert modes == {"run.sh": 0o755, "bytes": 0o644}
    assert not (out / ".git").exists()


async def test_no_filter_of_the_repo_runs_on_this_machine(tmp_path: Path) -> None:
    """Git LFS is one: the repo says which files it is for, and where to download them from."""
    (tmp_path / "repo").mkdir()
    files = {".gitattributes": "*.py filter=spy text eol=crlf\n", "app.py": "x = 1\n"}
    repo = await new_repo(tmp_path / "repo", dict(files))
    await repo.run("config", "filter.spy.smudge", f"touch {tmp_path}/ran; cat")
    await trees.export(repo, await repo.commit("main"), tmp_path / "out")
    assert (tmp_path / "out" / "app.py").read_bytes() == b"x = 1\n"
    assert not (tmp_path / "ran").exists()


async def made_by_hand(repo: GitRepo, *entries: bytes) -> str:
    """A commit that git would refuse to make from files."""
    process_input = repo.folder / "entries"
    process_input.write_bytes(b"".join(entries))
    tree = await repo.run("hash-object", "-t", "tree", "-w", "--literally", str(process_input))
    made = await repo.run(*IDENTITY, "commit-tree", tree.decode().strip(), "-m", "odd")
    return made.decode().strip()


async def test_a_path_cannot_lead_out_of_the_folder(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    repo = await new_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    blob = bytes.fromhex((await repo.run("rev-parse", "main:app.py")).decode())
    up = await made_by_hand(repo, b"100644 ../escaped\0" + blob)
    with pytest.raises(GitError, match="leads out"):
        await trees.export(repo, up, tmp_path / "out")
    assert not (tmp_path / "escaped").exists()


async def test_a_file_cannot_be_written_through_a_link(tmp_path: Path) -> None:
    """One name as a link to a folder outside, and again as a folder with a file in it."""
    (tmp_path / "repo").mkdir()
    (tmp_path / "outside").mkdir()
    repo = await new_repo(tmp_path / "repo", {"app.py": "x = 1\n", "where": f"{tmp_path}/outside"})
    link = bytes.fromhex((await repo.run("rev-parse", "main:where")).decode())
    folder = bytes.fromhex((await repo.run("rev-parse", "main^{tree}")).decode())
    both = await made_by_hand(repo, b"120000 a\0" + link, b"40000 a\0" + folder)
    with pytest.raises(FileExistsError):
        await trees.export(repo, both, tmp_path / "out")
    assert list((tmp_path / "outside").iterdir()) == []


async def test_a_missing_blob_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    repo = await new_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    blob = (await repo.run("rev-parse", "main:app.py")).decode().strip()
    (repo.folder / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    with pytest.raises(GitError, match="can't read"):
        await trees.export(repo, await repo.commit("main"), tmp_path / "out")


async def test_removing_what_untrusted_code_left(tmp_path: Path) -> None:
    (tmp_path / "outside").mkdir(mode=0o755)
    (tmp_path / "outside" / "kept").touch()
    locked = tmp_path / "left" / "a" / "b"
    locked.mkdir(parents=True)
    (locked / "file").touch()
    (locked / "link").symlink_to(tmp_path / "outside")
    locked.chmod(0)
    locked.parent.chmod(0)
    await trees.remove(tmp_path / "left")
    assert not (tmp_path / "left").exists()
    assert (tmp_path / "outside" / "kept").exists()
    assert stat.S_IMODE((tmp_path / "outside").stat().st_mode) == 0o755
    await trees.remove(tmp_path / "never there")


async def test_removing_folders_nested_too_deep_for_a_path(tmp_path: Path) -> None:
    (tmp_path / "left").mkdir()
    here = os.open(tmp_path / "left", os.O_RDONLY)
    for _ in range(3000):
        os.mkdir("deep", dir_fd=here)
        inner = os.open("deep", os.O_RDONLY, dir_fd=here)
        os.close(here)
        here = inner
    os.close(here)
    await trees.remove(tmp_path / "left")
    assert not (tmp_path / "left").exists()


async def test_removing_a_link_leaves_where_it_leads_alone(tmp_path: Path) -> None:
    """As in a run folder from somewhere else, whose workspace is a link to a home folder."""
    (tmp_path / "home" / "shared").mkdir(parents=True, mode=0o755)
    (tmp_path / "left").symlink_to(tmp_path / "home")
    await trees.remove(tmp_path / "left")
    assert not (tmp_path / "left").is_symlink()
    assert stat.S_IMODE((tmp_path / "home" / "shared").stat().st_mode) == 0o755

"""From claude-plugins-for-python-devs at d01b0a1, plugins/code-health/server/tests/test_edge_cases.py, rewritten to need no git."""

from tests import samples
from tests.fakes import FakeHistory
from tests.test_analysis import service_over


def test_explicit_paths_respect_exclude(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[tool.codehealth]\nexclude = ["vendor/**"]\n')
    files = {"src/a.py": samples.CLEAN, "vendor/b.py": samples.CLEAN}
    service = service_over(FakeHistory(files, []), tmp_path)
    assert service.review(["vendor/b.py"]).files_analysed == 0
    assert service.review(["**/*.py"]).files_analysed == 1

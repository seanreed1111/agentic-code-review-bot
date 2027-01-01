"""From claude-plugins-for-python-devs at d01b0a1, plugins/code-health/server/tests/test_edge_cases.py."""

from codehealth.protocols import Commit, FileChange
from tests.fakes import FakeHistory
from tests.test_analysis import service_over


def test_coupling_path_accepts_dot_slash(tmp_path):
    files = {p: "x = 1\n" for p in ("src/a.py", "src/b.py")}
    commits = [
        Commit(f"c{i}", 0, [FileChange("src/a.py", None, 1, 1), FileChange("src/b.py", None, 1, 1)])
        for i in range(5)
    ]
    service = service_over(FakeHistory(files, commits), tmp_path)
    pairs = service.coupling(path="./src/a.py").pairs
    assert [(pair.a, pair.b) for pair in pairs] == [("src/a.py", "src/b.py")]

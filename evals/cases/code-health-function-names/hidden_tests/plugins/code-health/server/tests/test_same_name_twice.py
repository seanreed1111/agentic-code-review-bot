"""From claude-plugins-for-python-devs at d01b0a1, plugins/code-health/server/tests/test_edge_cases.py, rewritten to need no git."""

from codehealth.analysis import compare_file
from codehealth.analyzer import PythonAnalyzer
from codehealth.config import Thresholds

NESTED = """\
        if self:
            if self:
                if self:
                    if self:
                        if self:
                            pass
"""
CLASS = """\
class C:
    @property
    def x(self):
{getter}        return 1

    @x.setter
    def x(self, v):
{setter}"""


def test_a_new_problem_in_a_getter_is_reported_beside_an_old_one_in_the_setter():
    before, after = (
        PythonAnalyzer().analyze("pkg/m.py", CLASS.format(getter=getter, setter=NESTED), Thresholds())
        for getter in ("", NESTED)
    )
    limits = Thresholds().model_dump()
    delta = compare_file("pkg/m.py", None, "modified", before, after, limits, detail=False)
    assert [smell.kind.value for smell in delta.smells_added] == ["deep_nesting"]

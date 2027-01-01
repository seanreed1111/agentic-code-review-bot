"""A pytest plugin that writes down how each of a project's own tests ended.

Like proof_plugin.py it runs inside the container, so the host checks what it writes. Standard
library and pytest only, and nothing newer than Python 3.12.
"""

import json

ORDER = ("passed", "broken", "failed")  # the last one wins when a test reports more than once


class OwnTests:
    def __init__(self, out):
        self.out, self.tests = out, {}

    def note(self, test, outcome):
        self.tests[test] = max(self.tests.get(test, "passed"), outcome, key=ORDER.index)

    def pytest_collectreport(self, report):
        if not report.passed:
            self.note(report.nodeid or "collection", "broken")

    def pytest_runtest_logreport(self, report):
        if report.when == "call" and not report.skipped:
            self.note(report.nodeid, report.outcome)
        elif not report.passed:  # a skipped test shows nothing either
            self.note(report.nodeid, "broken")

    def pytest_unconfigure(self):
        with open(self.out, "w", encoding="utf-8") as file:
            json.dump({"tests": self.tests}, file)


def pytest_addoption(parser):
    parser.addoption("--own-tests-out")


def pytest_configure(config):
    config.pluginmanager.register(OwnTests(config.getoption("--own-tests-out")))

"""A pytest plugin that says how the one test ended, and whether it ran the cited code.

It runs inside the container, next to code that isn't trusted, so the host checks what it writes.
Standard library and pytest only, and nothing newer than Python 3.12: it has to work in the
reviewed project's own environment.
"""

import json
import sys
from os.path import realpath

import pytest

TOOL = 4  # free for anyone in sys.monitoring. Coverage and debuggers have numbers of their own
IS_A_FUNCTION = 1  # CO_OPTIMIZED: set for functions, not for modules and class bodies


class Proof:
    def __init__(self, path, lines, only_in_functions, out):
        self.path, self.lines = realpath(path), lines
        self.only_in_functions, self.out = only_in_functions, out
        self.reached, self.is_over = False, False
        self.outcome, self.exception = "broken", "NoTestRan"
        self.is_settled = False
        events = sys.monitoring
        events.use_tool_id(TOOL, "review-bot")
        events.register_callback(TOOL, events.events.LINE, self.on_line)
        events.set_events(TOOL, events.events.LINE)

    def on_line(self, code, line):
        if (
            not self.is_over
            and any(first <= line <= last for first, last in self.lines)
            and (code.co_flags & IS_A_FUNCTION or not self.only_in_functions)
            and realpath(code.co_filename) == self.path
        ):
            self.reached = True
        return sys.monitoring.DISABLE  # once per line is enough

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item):
        """A function counts from here on, and not when something called it on import."""
        if self.only_in_functions:
            self.reached = False
            sys.monitoring.restart_events()

    def settle(self, outcome, exception):
        """The first failure counts. What goes wrong while cleaning up after it doesn't."""
        if not self.is_settled:
            self.outcome, self.exception = outcome, exception
            self.is_settled = outcome != "passed"

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items):
        if len(items) > 1:  # a fixture with several values, for example
            self.settle("broken", "MoreThanOneTest")
            items[:] = []

    def pytest_exception_interact(self, node, call, report):
        """Called for a test file that doesn't load. Name the error itself, not pytest's own."""
        if isinstance(report, pytest.CollectReport):
            error = call.excinfo.value
            self.settle("broken", type(error.__cause__ or error).__name__)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        report = (yield).get_result()
        name = type(call.excinfo.value).__name__ if call.excinfo else None
        self.is_over = report.when != "setup"  # what cleans up after the test doesn't count
        if report.when == "call" and not report.skipped:
            self.settle(report.outcome, name)
        elif not report.passed:
            self.settle("broken", name)

    def pytest_unconfigure(self):
        found = {
            "outcome": self.outcome,
            "exception": self.exception,
            "reached_cited_line": self.reached,
        }
        with open(self.out, "w", encoding="utf-8") as file:
            json.dump(found, file)


def pytest_addoption(parser):
    parser.addoption("--cited", help="PATH:FIRST-LAST, with a comma between ranges")
    parser.addoption("--cited-only-in-functions", action="store_true")
    parser.addoption("--proof-out")


def pytest_configure(config):
    path, lines = config.getoption("--cited").rsplit(":", 1)
    ranges = [tuple(map(int, each.split("-"))) for each in lines.split(",")]
    only_in_functions = config.getoption("--cited-only-in-functions")
    out = config.getoption("--proof-out")
    config.pluginmanager.register(Proof(path, ranges, only_in_functions, out))

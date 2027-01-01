"""From claude-plugins-for-python-devs at a6779c5, tests/test_gate.py."""

from tests.test_gate import PreRunCase as _PreRunCase


class AllowGuard(_PreRunCase):
    def test_reading_or_mentioning_an_allow_file_is_not_stopped(self) -> None:
        state = self.data / "gate" / "s1"
        for command in (
            "grep -rn session-allowed-tools.json hooks 2>/dev/null",
            f"cat {state}/session-allowed-scripts.json",
            'git commit -m "Guard session-allowed-tools.json in the install step"',
            "grep session-allowed-tools.json hooks/gate.py | head -5",
        ):
            self.assertIsNone(self.bash(command), command)
        out = self.pre_run(
            "PowerShell", {"command": f"Get-Content {state}/session-allowed-tools.json"}
        )
        self.assertIsNone(out)

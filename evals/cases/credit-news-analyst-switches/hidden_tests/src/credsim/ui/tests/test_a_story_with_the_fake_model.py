"""Written for this case."""

from pathlib import Path

import pytest

from credsim import app
from credsim.adapters.llm.fake_model import FakeModelClient
from credsim.ui.tests.test_dashboard import open_dashboard


def test_a_visitor_without_the_code_never_reaches_the_paid_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    paid = []

    def live(settings: object) -> FakeModelClient:
        paid.append(settings)
        return FakeModelClient()

    monkeypatch.setattr(app, "_live_llm", live)
    key = {"ANTHROPIC_API_KEY": "sk-ant-FAKEFAKEFAKE"}
    dashboard = open_dashboard(monkeypatch, tmp_path, env=key)
    dashboard.text_area(key="story").set_value("Brazil's real fell 20% against the dollar")
    dashboard.button(key="assess").click().run()
    assert not dashboard.exception
    assert not paid

import pytest

from kitt.core import i18n


@pytest.fixture(autouse=True)
def _turkish_by_default(monkeypatch, tmp_path):
    monkeypatch.setattr("kitt.core.rules.default_rules_path", lambda: tmp_path / "rules.md")
    i18n.set_language("tr")
    monkeypatch.setattr("kitt.app.set_language", lambda lang: None)
    yield
    i18n.set_language("tr")

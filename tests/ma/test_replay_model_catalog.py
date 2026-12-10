import pytest

from team_ma.replay_models import supported_models
from teamEvolver.managed_agents import MAError


def test_only_credential_visible_and_ma_supported_versions_are_selectable():
    table = '<span id="support-list"></span>\n| `allowed` | high |\n| `not-visible` | low |\n<span id="end">'
    assert supported_models({"data": [{"id": "allowed"}, {"id": "image"}, {"id": "allowed"}]}, table) == ["allowed"]
    assert supported_models({"data": []}, table) == []
    with pytest.raises(MAError, match="InvalidModelCatalog"):
        supported_models({"data": []}, "changed document")

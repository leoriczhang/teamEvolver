import pytest

from team_ma.schemas import validate_config


@pytest.mark.parametrize(("overrides", "expected_url"), [
    ({}, "https://ark.cn-beijing.volces.com/api/v3"),
    ({"provider": "byteplus-managed-agents"}, "https://ark.ap-southeast.bytepluses.com/api/v3"),
    ({"provider": "byteplus-managed-agents", "ma_base_url": "https://custom.example/api/v3"},
     "https://custom.example/api/v3"),
])
def test_connection_uses_selected_platform_unless_url_is_explicit(overrides, expected_url):
    config = validate_config(dict(display_name="Example", entry_agent_id="agent", ma_secret_ref="ma-key",
                                  tenant_token_ref="tenant-key", **overrides))
    assert config["ma_base_url"] == expected_url

from unittest.mock import Mock

import pytest

from teamEvolver.client.http import API, ProbeError, require_ready


@pytest.mark.parametrize(("body", "accept"), [
    ({"ready": True, "role": "api"}, True),
    ({"ready": True, "role": "all"}, True),
    ({"ready": True, "role": "worker"}, False),
    ({"ready": False, "role": "all"}, False),
    ({"ready": True}, False),
    ({"ready": True, "role": ["api"]}, False),
])
def test_readiness_requires_a_ready_role_that_serves_the_api(monkeypatch, body, accept):
    request = Mock(return_value=(200, {}, body))
    monkeypatch.setattr(API, "request", request)
    target = "http://127.0.0.1:52010"
    if accept:
        require_ready(target, "pilot")
    else:
        with pytest.raises(ProbeError, match="not a ready TE API") as error:
            require_ready(target, "pilot")
        assert error.value.code == "TE_NOT_READY"
    request.assert_called_once_with("GET", "/readyz")

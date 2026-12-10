import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from team_ma.replay_support import send_replay_message
from team_ma.schemas import BYOK_MA_ORIGIN, BYOK_MODEL_URL, BYOK_SECRET_PURPOSE, public_config

EP = "ep-zebra"
SID = "sesn-owned"
MODEL = {"id": EP, "provider": "ark_net", "protocol": "openai_responses", "base_url": BYOK_MODEL_URL}


@pytest.mark.parametrize("case", ["matching", "different_ep", "wrong_target", "wrong_owner", "wrong_origin", "native"])
def test_replay_model_header_is_limited_to_owned_matching_session(case):
    ref = "sref_local"
    token = "fake-model-credential"
    record = {
        "config": {"replay_model_secret_refs": {EP: ref}, "replay_model_id": "new-model" if case == "native" else ""},
        "agent_graph": {"entry_agent_id": "root", "agents": {"root": {
            "model": {**MODEL, "id": "ep-other" if case == "different_ep" else EP},
        }}},
    }
    client = SimpleNamespace(
        base_url="https://other.example/api/v3" if case == "wrong_origin" else BYOK_MA_ORIGIN,
        request=AsyncMock(return_value={
            "id": SID,
            "tags": [{"key": "te-replay", "value": "other" if case == "wrong_owner" else "owner"}],
            "agent": {"model": {**MODEL, "base_url": "https://other.example" if case == "wrong_target" else
                                BYOK_MODEL_URL}},
        }),
    )

    @asynccontextmanager
    async def tenant_tx(tenant):
        assert tenant == "video"
        yield "tenant-db"

    secrets = SimpleNamespace(describe=AsyncMock(return_value={"purpose": f"{BYOK_SECRET_PURPOSE}:{EP}"}),
                              resolve=AsyncMock(return_value=token))
    services = SimpleNamespace(tx=SimpleNamespace(tenant_tx=tenant_tx), extras={"secret_repo": secrets})
    for _ in range(2):
        if case in {"wrong_origin", "wrong_target", "wrong_owner"}:
            with pytest.raises(ValueError, match="Replay model BYOK"):
                asyncio.run(send_replay_message(services, "video", client, record, "owner", SID, []))
            assert all(call.args[0] != "POST" for call in client.request.await_args_list)
        else:
            asyncio.run(send_replay_message(services, "video", client, record, "owner", SID, []))
            args, kwargs = client.request.await_args
            assert args == ("POST", f"sessions/{SID}/events")
            assert token not in str(kwargs["json"])
            if case == "matching":
                assert kwargs["headers"] == {"X-User-Model-Header-Authorization": f"Bearer {token}"}
                secrets.resolve.assert_awaited_with("tenant-db", secret_ref=ref)
            else:
                assert "headers" not in kwargs
    assert secrets.resolve.await_count == (2 if case == "matching" else 0)
    assert public_config(record["config"])["replay_byok_model_ids"] == [EP]
    assert ref not in str(public_config(record["config"]))

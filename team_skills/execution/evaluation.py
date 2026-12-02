"""Business-Agent evaluation selection, independent of its Prompt release."""
from __future__ import annotations

import copy

from team_replay.config import ReplayConfig, load_replay_config
from team_replay.evaluation import normalize_evaluation

from .repository import ExecutionRepository


def profile_evaluation(replay, profile):
    """A missing override inherits the tenant policy; an explicit default mode does not."""
    configured = profile.get("replay_evaluation")
    evaluation = normalize_evaluation(replay.config["evaluation"] if configured is None else configured)
    return ReplayConfig(replay.revision, {**copy.deepcopy(replay.config), "evaluation": evaluation})


async def load_execution_replay_config(configs, conn, tx, profile_id=""):
    replay = await load_replay_config(configs, conn)
    if not profile_id:
        return replay
    profile = await ExecutionRepository(tx).profile(conn, profile_id)
    return profile_evaluation(replay, profile)


def evaluation_payload(replay, profile):
    return {
        "revision": profile["revision"], "execution_profile_id": profile["profile_id"],
        "source": "tenant_default" if profile.get("replay_evaluation") is None else "profile",
        "evaluation": profile_evaluation(replay, profile).config["evaluation"],
    }

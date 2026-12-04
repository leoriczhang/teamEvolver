"""Frozen workflow grouping and metadata renderers using the existing OV file Map."""

from __future__ import annotations

from teamEvolver.prompts.mining.common import MINING_INTENT_GUIDANCE
from teamEvolver.prompts.mining.workflow import (
    METADATA_RULES_TEMPLATE,
    PARTITION_RULES_TEMPLATE,
)

from .compile_strategy import compiler_business_policy, render_single_stage_compiler
from .workflow_metadata import OUTPUT_SCHEMA as METADATA_SCHEMA
from .workflow_metadata import PROTOCOL as METADATA_PROTOCOL
from .workflow_partition import CAPACITY_SCHEMA as PARTITION_CAPACITY_SCHEMA
from .workflow_partition import OUTPUT_SCHEMA as PARTITION_SCHEMA
from .workflow_partition import PROTOCOL as PARTITION_PROTOCOL

PARTITION_STAGE = "workflow_partition"
METADATA_STAGE = "workflow_metadata"

PARTITION_RULES = PARTITION_RULES_TEMPLATE.format(
    protocol=PARTITION_PROTOCOL, schema=PARTITION_SCHEMA, capacity_schema=PARTITION_CAPACITY_SCHEMA,
)
METADATA_RULES = METADATA_RULES_TEMPLATE.format(protocol=METADATA_PROTOCOL, schema=METADATA_SCHEMA)


def _inherited_policy(base_body: str, stages: tuple[str, ...]) -> str:
    """Keep applicable explicit business policy without copying old output contracts."""
    policy = compiler_business_policy(base_body)
    return "".join(
        "Inherited custom policy for " + stage + ":\n" + policy["stages"][stage] + "\n\n"
        for stage in stages if stage in policy["stages"]
    )


def render_workflow_partition_compiler(base_body: str) -> str:
    """Render a pure method partition, independent of candidate-metadata output limits."""
    inherited = _inherited_policy(base_body, ("merge_index", "merge_batch", "direct_workflow", "plan"))
    return render_single_stage_compiler(
        base_body, PARTITION_STAGE, inherited + PARTITION_RULES + MINING_INTENT_GUIDANCE,
    )


def render_workflow_metadata_compiler(base_body: str) -> str:
    """Render one final workflow's canonical metadata without repeating its lineage."""
    inherited = _inherited_policy(base_body, ("direct_workflow", "plan"))
    return render_single_stage_compiler(base_body, METADATA_STAGE, inherited + METADATA_RULES + MINING_INTENT_GUIDANCE)

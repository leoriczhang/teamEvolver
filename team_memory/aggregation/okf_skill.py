"""User-editable OKF Skill for the aggregation compile pass.

The aggregation Skill is an ordinary OpenViking compile Skill; users own its
content so they can tune the OKF contract (frontmatter, type mapping, cross
references, dedup/conflict rules). This module only provides:

- a sensible default body that encodes the §7.1/§7.2/§7.3 contract discussed
  with the customer, with two corrections baked in:
    * an ``index`` page type is included, and
    * cross references use standard Markdown links, not ``[[wikilink]]``
      (OpenViking's renderer only builds relations from Markdown links).
- a stable fingerprint used by the incremental state to force a full
  recompile when the Skill changes.

Reading/writing the Skill content in OpenViking is done by the service via the
CLI/HTTP layer; here we keep the default text and fingerprint helper only.
"""

from __future__ import annotations

import hashlib

from teamEvolver.prompts.memory.templates import (
    DEFAULT_OKF_SKILL_BODY as DEFAULT_OKF_SKILL_BODY,
)

DEFAULT_OKF_SKILL_NAME = "team-memory-okf"

# NOTE: kept intentionally close to the customer's §7 contract, corrected for
# OpenViking compatibility. Users may replace this wholesale.


def skill_fingerprint(body: str) -> str:
    """Stable fingerprint of the Skill body for incremental invalidation."""
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()

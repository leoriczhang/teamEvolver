"""Load the independent router compiler; semantic extraction stays inside its Skill."""

from teamEvolver.prompts.mining.assets import COMPILER_SKILLS_ROOT

from .compiler_assets import load_compiler_assets

PROTOCOL = "te-existing-skill-router.v4"
_ROOT = COMPILER_SKILLS_ROOT / "skill-router-v4"
AUXILIARY_FILES, SKILL_BODY = load_compiler_assets(_ROOT, ("scripts/assemble_router.py",))

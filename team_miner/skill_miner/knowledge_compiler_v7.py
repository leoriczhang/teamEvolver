"""Load the self-contained compiler Skill; business preparation stays inside its assets."""


from teamEvolver.prompts.mining.assets import COMPILER_SKILLS_ROOT

from .compiler_assets import POINT_COMPILER_ASSET_PATHS, load_compiler_assets

PROTOCOL = "te-knowledge-point-skill-mining.v7"
_ROOT = COMPILER_SKILLS_ROOT / "knowledge-point-v7"
AUXILIARY_FILES, SKILL_BODY = load_compiler_assets(_ROOT, POINT_COMPILER_ASSET_PATHS)
SOURCE_INDEX = AUXILIARY_FILES["references/source-index.md"]
POINT_PLANNING = AUXILIARY_FILES["references/point-planning.md"]
POINT_AUTHORING = AUXILIARY_FILES["references/point-authoring.md"]

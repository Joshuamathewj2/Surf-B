"""Skill system — reusable multi-tool compositions."""

from surf.skills.dependency import (
    DependencyCycleError,
    DepthExceededError,
    build_dependency_graph,
    compute_capability_union,
    validate_dependencies,
)
from surf.skills.executor import SkillExecutor, SkillResult
from surf.skills.importer import ImportResult, SkillImporter
from surf.skills.loader import (
    discover_skills,
    load_skill,
    load_skill_directory,
    load_skill_markdown,
)
from surf.skills.manager import SkillManager
from surf.skills.parser import SkillParseError, SkillParser
from surf.skills.tool_adapter import SkillTool
from surf.skills.tool_translator import TOOL_TRANSLATION, ToolTranslator
from surf.skills.types import SkillManifest, SkillStep

__all__ = [
    "DependencyCycleError",
    "DepthExceededError",
    "ImportResult",
    "SkillExecutor",
    "SkillImporter",
    "SkillManager",
    "SkillManifest",
    "SkillParseError",
    "SkillParser",
    "SkillResult",
    "SkillStep",
    "SkillTool",
    "TOOL_TRANSLATION",
    "ToolTranslator",
    "build_dependency_graph",
    "compute_capability_union",
    "discover_skills",
    "load_skill",
    "load_skill_directory",
    "load_skill_markdown",
    "validate_dependencies",
]

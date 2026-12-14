"""Skill source resolvers — Hermes, OpenClaw, generic GitHub."""

from surf.skills.sources.base import ResolvedSkill, SourceResolver
from surf.skills.sources.github import GitHubResolver
from surf.skills.sources.hermes import HERMES_REPO_URL, HermesResolver
from surf.skills.sources.openclaw import OPENCLAW_REPO_URL, OpenClawResolver

__all__ = [
    "GitHubResolver",
    "HERMES_REPO_URL",
    "HermesResolver",
    "OPENCLAW_REPO_URL",
    "OpenClawResolver",
    "ResolvedSkill",
    "SourceResolver",
]

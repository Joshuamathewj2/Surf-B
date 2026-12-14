"""External-framework subprocess backends (Hermes Agent, OpenClaw)."""

from surf.evals.backends.external.hermes_agent import HermesBackend
from surf.evals.backends.external.openclaw import OpenClawBackend

__all__ = ["HermesBackend", "OpenClawBackend"]

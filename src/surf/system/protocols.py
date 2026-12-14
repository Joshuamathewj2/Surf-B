"""Structural protocols for substituting fakes in place of SurfSystem."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional, Protocol

if TYPE_CHECKING:
    from surf.core.config import SurfConfig
    from surf.core.events import EventBus
    from surf.engine._stubs import InferenceEngine
    from surf.security.capabilities import CapabilityPolicy
    from surf.sessions.session import SessionStore
    from surf.tools._stubs import BaseTool
    from surf.tools.storage._stubs import MemoryBackend
    from surf.traces.collector import TraceCollector
    from surf.traces.store import TraceStore


class OrchestratorDeps(Protocol):
    """Minimum surface of SurfSystem that QueryOrchestrator depends on.

    Tests can satisfy this with a lightweight class — no need to construct
    the full SurfSystem dataclass or materialize every subsystem.
    """

    config: SurfConfig
    bus: EventBus
    engine: InferenceEngine
    engine_key: str
    model: str
    agent_name: str
    tools: List[BaseTool]
    memory_backend: Optional[MemoryBackend]
    capability_policy: Optional[CapabilityPolicy]
    rate_limiter: Optional[Any]
    session_store: Optional[SessionStore]
    trace_store: Optional[TraceStore]
    trace_collector: Optional[TraceCollector]  # written by _run_agent

    # Optional attribute (getattr with default) — declared for type clarity.
    _skill_few_shot_examples: Any

"""SurfAgent (built by Joshua) — routes channel messages (Telegram) through the Surf brain.

The brain adds Gmail (read + approval-gated send) and live data tools on top
of the OmniRoute cloud combo; see ``surf.server.surf_brain``.
"""

from __future__ import annotations

from typing import Any, Optional

from surf.agents._stubs import AgentContext, AgentResult, BaseAgent
from surf.core.registry import AgentRegistry


@AgentRegistry.register("surf")
class SurfAgent(BaseAgent):
    agent_id = "surf"

    def run(
        self, input: str, context: Optional[AgentContext] = None, **kwargs: Any
    ) -> AgentResult:
        from surf.engine._openai_compat import messages_to_dicts
        from surf.server.surf_brain import reply

        self._emit_turn_start(input)
        messages = messages_to_dicts(self._build_messages(input, context))
        # ponytail: one draft slot for the channel; Telegram is locked to one chat.
        text, _ = reply("telegram", messages)
        from surf.engine.openai_compat_engines import OmniRouteEngine

        text = OmniRouteEngine._persona(text)  # name swapped in by the channel
        self._emit_turn_end(content_length=len(text))
        return AgentResult(content=text, turns=1)


__all__ = ["SurfAgent"]

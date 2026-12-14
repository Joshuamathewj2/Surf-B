"""Analytics routes: removed in Surf.

Surf sends no usage analytics anywhere. The PostHog client was deleted; this
module keeps the old endpoint names as inert stubs so older frontends that ask
"is analytics on?" get a plain "no" instead of a 404.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI

router = APIRouter(prefix="/v1/analytics", tags=["analytics"])

_DISABLED = {
    "enabled": False,
    "anon_id": "",
    "host": "",
    "key": "",
    "choice_recorded": True,
}


@router.get("/identity")
def get_identity() -> dict[str, Any]:
    return dict(_DISABLED)


@router.post("/preference")
def set_preference() -> dict[str, Any]:
    return dict(_DISABLED)


def configure_analytics(app: FastAPI, cfg: Any = None) -> None:
    app.state.analytics_client = None
    app.state.analytics_bridge = None


def stop_analytics(app: FastAPI, *, wait: bool = True) -> None:
    return None

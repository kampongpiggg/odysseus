"""Image generation routes — /api/imagegen/*.

Atelier's serving layer (D&D refactor, Phase 2): render a prompt locally via the
configured backend (ComfyUI today) and land the result in the Gallery. Owner-scoped;
honors the admin ``image_gen_enabled`` gate. Generation is awaited inline — the
backend polls ComfyUI internally, so a request returns once the image is ready.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from src.auth_helpers import _auth_disabled, get_current_user

logger = logging.getLogger(__name__)


class GenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8000)
    negative_prompt: str = Field(default="", max_length=4000)
    width: Optional[int] = Field(default=None, ge=256, le=1536)
    height: Optional[int] = Field(default=None, ge=256, le=1536)
    steps: Optional[int] = Field(default=None, ge=1, le=150)
    cfg: Optional[float] = Field(default=None, ge=0, le=30)
    seed: Optional[int] = Field(default=None, ge=-1)
    album_name: str = Field(default="", max_length=200)


def _overrides(body: GenerateRequest) -> dict:
    out = {}
    for key in ("width", "height", "steps", "cfg", "seed"):
        val = getattr(body, key)
        if val is not None:
            out[key] = val
    return out


def setup_imagegen_routes(service=None) -> APIRouter:
    from services.imagegen.service import ImageGenService

    router = APIRouter(prefix="/api/imagegen", tags=["imagegen"])
    svc = service or ImageGenService()

    def _require_user(request: Request) -> str:
        user = get_current_user(request)
        if not user:
            if _auth_disabled():
                return ""
            raise HTTPException(401, "Not authenticated")
        return user

    def _require_enabled() -> None:
        from src.settings import get_setting
        if not get_setting("image_gen_enabled", True):
            raise HTTPException(403, "Image generation is disabled by the administrator.")

    @router.get("/config")
    async def imagegen_config(request: Request):
        """Readiness for the UI: backend config + a live reachability probe."""
        _require_user(request)
        from services.imagegen.service import config_status, make_backend
        from src.settings import get_setting

        status = config_status()
        status["enabled"] = bool(get_setting("image_gen_enabled", True))
        backend_ok, reason = False, ""
        try:
            backend_ok, reason = await make_backend().health()
        except Exception as e:
            reason = str(e)
        status["backend_ok"] = backend_ok
        status["backend_reason"] = reason
        status["ready"] = bool(status["enabled"] and status["checkpoint_configured"] and backend_ok)
        return status

    @router.post("/generate")
    async def imagegen_generate(body: GenerateRequest, request: Request):
        user = _require_user(request)
        _require_enabled()

        album_id = None
        if body.album_name.strip():
            from services.imagegen.service import ensure_album
            album_id = ensure_album(user, body.album_name.strip())

        try:
            images = await svc.generate(
                body.prompt,
                body.negative_prompt,
                owner=user,
                album_id=album_id,
                overrides=_overrides(body),
            )
        except ValueError as e:
            raise HTTPException(400, str(e))
        except TimeoutError as e:
            raise HTTPException(504, str(e))
        except Exception as e:
            logger.error("imagegen generate failed: %s", e, exc_info=True)
            raise HTTPException(502, f"Image generation failed: {e}")

        return {"images": images, "count": len(images)}

    return router

"""Lorekeeper routes — /api/lorekeeper/*.

Paste a Homebrewery session recap and run the recap→draft pipeline as a background
job: ``run`` starts it, ``stream`` (SSE) / ``status`` report progress, ``result``
returns the run summary, and ``cancel`` stops it. Jobs are owner-scoped and live
in memory (see ``LorekeeperHandler``); the drafts they produce land in
``<vault>/_inbox/``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from src.auth_helpers import _auth_disabled, get_current_user

logger = logging.getLogger(__name__)

_JOB_ID_RE = re.compile(r"^lk-[a-zA-Z0-9]{1,32}$")


class LorekeeperRunRequest(BaseModel):
    recap: str = Field(..., min_length=1)
    session_label: str = Field(default="", max_length=120)


def setup_lorekeeper_routes(lorekeeper_handler) -> APIRouter:
    router = APIRouter(prefix="/api/lorekeeper", tags=["lorekeeper"])

    def _require_user(request: Request) -> str:
        user = get_current_user(request)
        if not user:
            if _auth_disabled():
                return ""
            raise HTTPException(401, "Not authenticated")
        return user

    def _validate_job_id(job_id: str) -> None:
        if not _JOB_ID_RE.fullmatch(job_id):
            raise HTTPException(400, "Invalid job ID format")

    def _owned_entry(job_id: str, user: str) -> dict:
        """Return the job entry iff it exists and belongs to the caller, else 404.
        404 (not 403) so a job's existence isn't revealed to other users."""
        entry = lorekeeper_handler.get(job_id)
        if entry is None or entry.get("owner", "") != user:
            raise HTTPException(404, "No Lorekeeper job found")
        return entry

    @router.get("/config")
    async def lorekeeper_config(request: Request):
        """Readiness for the UI: is the vault valid and an LLM resolvable?
        Cheap — checks settings/endpoint config, does not call the model."""
        user = _require_user(request)
        from services.vault.paths import get_vault_path, validate_vault_path

        vault_path = get_vault_path()
        vault_ok, vault_reason = validate_vault_path(vault_path)

        llm_ok, llm_reason = True, ""
        try:
            from services.lorekeeper.service import make_llm
            make_llm(owner=user)
        except Exception as e:
            llm_ok, llm_reason = False, str(e)

        return {
            "vault_configured": vault_ok,
            "vault_reason": vault_reason,
            "vault_path": vault_path,
            "llm_configured": llm_ok,
            "llm_reason": llm_reason,
        }

    @router.post("/run")
    async def lorekeeper_run(body: LorekeeperRunRequest, request: Request):
        user = _require_user(request)

        # Fail fast (before launching a task) if the vault or LLM isn't set up,
        # so the user gets an actionable error instead of a silent job error.
        from services.vault.paths import get_vault_path, validate_vault_path
        ok, reason = validate_vault_path(get_vault_path())
        if not ok:
            raise HTTPException(400, f"Vault not configured: {reason}")

        from services.lorekeeper.service import make_llm
        try:
            llm = make_llm(owner=user)
        except Exception as e:
            raise HTTPException(400, str(e))

        job_id = f"lk-{uuid.uuid4().hex[:12]}"
        lorekeeper_handler.start(
            job_id=job_id,
            recap_md=body.recap,
            llm=llm,
            owner=user,
            session_label=body.session_label.strip(),
        )
        return {"job_id": job_id, "status": "running"}

    @router.get("/status/{job_id}")
    async def lorekeeper_status(job_id: str, request: Request):
        user = _require_user(request)
        _validate_job_id(job_id)
        _owned_entry(job_id, user)
        return lorekeeper_handler.get_status(job_id)

    @router.post("/cancel/{job_id}")
    async def lorekeeper_cancel(job_id: str, request: Request):
        user = _require_user(request)
        _validate_job_id(job_id)
        _owned_entry(job_id, user)
        return {"cancelled": lorekeeper_handler.cancel(job_id)}

    @router.post("/result/{job_id}")
    async def lorekeeper_result(job_id: str, request: Request):
        user = _require_user(request)
        _validate_job_id(job_id)
        _owned_entry(job_id, user)
        return lorekeeper_handler.get_result(job_id)

    @router.get("/stream/{job_id}")
    async def lorekeeper_stream(job_id: str, request: Request):
        user = _require_user(request)
        _validate_job_id(job_id)
        _owned_entry(job_id, user)

        async def _generate():
            last_progress = None
            while True:
                status = lorekeeper_handler.get_status(job_id)
                if status is None:
                    yield f"data: {json.dumps({'status': 'not_found'})}\n\n"
                    return
                st = status.get("status", "")
                progress = status.get("progress", {})
                if progress != last_progress:
                    last_progress = progress
                    yield f"data: {json.dumps({**progress, 'status': st})}\n\n"
                if st != "running":
                    final = {"status": st, "final": True}
                    entry = lorekeeper_handler.get(job_id) or {}
                    if st == "error" and entry.get("error"):
                        final["error"] = str(entry["error"])[:500]
                    if st == "done" and entry.get("result"):
                        final["result"] = entry["result"]
                    yield f"data: {json.dumps(final)}\n\n"
                    return
                await asyncio.sleep(1.0)

        return StreamingResponse(
            _generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router

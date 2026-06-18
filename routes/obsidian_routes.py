"""Obsidian-vault routes — /api/obsidian/*.

The Library's window onto the Obsidian vault (the campaign wiki). Currently
exposes the link graph for the force-directed view; note browsing can hang off
the same prefix later.

NB: distinct from ``routes/vault_routes.py``, which is the Bitwarden/Vaultwarden
*password* vault — a name collision, not the same thing.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.middleware import require_admin
from src.auth_helpers import _auth_disabled, get_current_user

logger = logging.getLogger(__name__)

# In-memory Vault→Brain ingest job per owner ("" for the no-auth owner). One run
# at a time per owner; status is polled by the Brain UI.
_INGEST_JOBS: dict = {}


class BrainIngestRequest(BaseModel):
    include_dm: bool = False
    max_notes: int = 60


def setup_obsidian_routes(memory_manager=None, memory_vector=None) -> APIRouter:
    router = APIRouter(prefix="/api/obsidian", tags=["obsidian"])

    def _require_user(request: Request) -> str:
        user = get_current_user(request)
        if not user:
            if _auth_disabled():
                return ""
            raise HTTPException(401, "Not authenticated")
        return user

    @router.get("/config")
    async def obsidian_config(request: Request):
        """Is a valid Obsidian vault configured? (cheap — no scan)."""
        _require_user(request)
        from services.vault.paths import get_vault_path, validate_vault_path

        vault_path = get_vault_path()
        ok, reason = validate_vault_path(vault_path)
        return {"vault_configured": ok, "vault_reason": reason, "vault_path": vault_path}

    @router.get("/graph")
    async def obsidian_graph(request: Request, include_dm: bool = False):
        """Force-directed link graph of the vault (nodes = notes, edges = links).

        Player-facing by default; ``include_dm=true`` is admin-gated so DM-only
        notes never leak to non-admins (the design spec's spoiler boundary).
        """
        _require_user(request)
        from services.vault.paths import get_vault_path, validate_vault_path

        vault_path = get_vault_path()
        ok, reason = validate_vault_path(vault_path)
        if not ok:
            raise HTTPException(400, f"Vault not configured: {reason}")

        if include_dm:
            require_admin(request)  # DM-only notes are admin-only

        from services.vault.graph import build_graph

        # Scan + build off the event loop; a large vault walk is blocking I/O.
        graph = await asyncio.to_thread(build_graph, vault_path, include_dm)
        return graph

    # ── Vault → Brain ingestion ──────────────────────────────────────────────

    @router.post("/brain/ingest")
    async def brain_ingest(req: BrainIngestRequest, request: Request):
        """Kick off reading the vault into the Brain (durable in-world lore) as a
        background job. One run per owner; poll ``/brain/ingest/status``."""
        user = _require_user(request)
        if memory_manager is None:
            raise HTTPException(503, "Memory store unavailable")

        from services.vault.paths import get_vault_path, validate_vault_path
        vault_path = get_vault_path()
        ok, reason = validate_vault_path(vault_path)
        if not ok:
            raise HTTPException(400, f"Vault not configured: {reason}")

        if req.include_dm:
            require_admin(request)  # DM-only notes are admin-only

        existing = _INGEST_JOBS.get(user)
        if existing and existing.get("status") == "running":
            return {"status": "running", **existing}

        from services.lorekeeper.service import make_llm
        try:
            llm = make_llm(owner=user)
        except Exception as e:
            raise HTTPException(400, str(e))

        max_notes = max(1, min(int(req.max_notes or 60), 300))
        state = {"status": "running", "scanned": 0, "total": 0, "current": "", "added": 0, "candidates": 0, "error": ""}
        _INGEST_JOBS[user] = state

        async def _run():
            try:
                from services.vault.brain_ingest import ingest_vault_to_brain

                def _progress(i, total, title):
                    state.update(scanned=i, total=total, current=title or "")

                result = await ingest_vault_to_brain(
                    vault_path, llm, memory_manager, memory_vector,
                    owner=user, include_dm=req.include_dm, max_notes=max_notes,
                    progress=_progress,
                )
                state.update(status="done", **result)
            except Exception as e:
                logger.error("Vault→Brain ingest failed: %s", e, exc_info=True)
                state.update(status="error", error=str(e)[:300])

        asyncio.create_task(_run())
        return {"status": "running"}

    @router.get("/brain/ingest/status")
    async def brain_ingest_status(request: Request):
        user = _require_user(request)
        return _INGEST_JOBS.get(user) or {"status": "idle"}

    @router.post("/brain/learn-style")
    async def brain_learn_style(request: Request):
        """Distil the house writing style (vault + Critical Role wiki + Wikipedia)
        into editable ``style`` memories in the Brain. Synchronous: one fetch
        (cached) + one LLM call. Returns ``{added, rules}``."""
        user = _require_user(request)
        if memory_manager is None:
            raise HTTPException(503, "Memory store unavailable")

        from services.lorekeeper.service import make_llm
        try:
            llm = make_llm(owner=user)
        except Exception as e:
            raise HTTPException(400, str(e))

        from services.vault.paths import get_vault_path, validate_vault_path
        vault_path = get_vault_path()
        vault_ok, _ = validate_vault_path(vault_path)

        from services.lorekeeper.style_learn import learn_style_to_brain
        try:
            result = await learn_style_to_brain(
                llm, memory_manager, memory_vector,
                owner=user, vault_root=(vault_path if vault_ok else None),
            )
        except Exception as e:
            logger.error("Style→Brain learn failed: %s", e, exc_info=True)
            raise HTTPException(500, f"Style learning failed: {str(e)[:200]}")
        return result

    return router

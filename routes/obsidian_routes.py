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

from core.middleware import require_admin
from src.auth_helpers import _auth_disabled, get_current_user

logger = logging.getLogger(__name__)


def setup_obsidian_routes() -> APIRouter:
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

    return router

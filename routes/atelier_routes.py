"""Atelier routes — /api/atelier/*.

The character "bible" backend (D&D refactor, Phase 2): owner-scoped CRUD over
:class:`~core.database.Character`, a loose-reference semantic search, and the
prompt compiler. Each mutation best-effort syncs the ChromaDB index
(:mod:`services.atelier.bible_vector`) so search stays current; a Chroma outage
never fails a write.

Image *serving* (ComfyUI / SDXL) is a later slice — ``/compile`` returns a
ready-to-generate prompt, it does not render anything yet.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from src.auth_helpers import _auth_disabled, get_current_user

logger = logging.getLogger(__name__)

_CHAR_ID_RE = re.compile(r"^[a-f0-9]{32}$")


class CharacterCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    race: str = Field(default="", max_length=120)
    char_class: str = Field(default="", max_length=120)
    descriptors: Dict[str, Any] = Field(default_factory=dict)
    personality: Any = Field(default_factory=list)
    evolution_log: List[Dict[str, Any]] = Field(default_factory=list)
    ref_album_id: str = Field(default="", max_length=200)
    negative_prompt: str = Field(default="", max_length=2000)


class CharacterUpdate(BaseModel):
    # All optional — only provided fields are patched.
    name: Optional[str] = Field(default=None, max_length=200)
    race: Optional[str] = Field(default=None, max_length=120)
    char_class: Optional[str] = Field(default=None, max_length=120)
    descriptors: Optional[Dict[str, Any]] = None
    personality: Any = None
    evolution_log: Optional[List[Dict[str, Any]]] = None
    ref_album_id: Optional[str] = Field(default=None, max_length=200)
    negative_prompt: Optional[str] = Field(default=None, max_length=2000)


class EvolutionEntry(BaseModel):
    note: str = Field(..., min_length=1, max_length=500)
    date: str = Field(default="", max_length=120)


class CompileRequest(BaseModel):
    character_id: str = Field(default="", max_length=64)
    reference: str = Field(default="", max_length=300)
    scene: str = Field(default="", max_length=1000)
    extra_negative: str = Field(default="", max_length=1000)


class GenerateForCharacterRequest(BaseModel):
    scene: str = Field(default="", max_length=1000)
    extra_negative: str = Field(default="", max_length=1000)
    width: Optional[int] = Field(default=None, ge=256, le=1536)
    height: Optional[int] = Field(default=None, ge=256, le=1536)
    seed: Optional[int] = Field(default=None, ge=-1)


def setup_atelier_routes(bible_store=None) -> APIRouter:
    from services.atelier.bible import BibleStore

    router = APIRouter(prefix="/api/atelier", tags=["atelier"])
    store = bible_store or BibleStore()

    def _require_user(request: Request) -> str:
        user = get_current_user(request)
        if not user:
            if _auth_disabled():
                return ""
            raise HTTPException(401, "Not authenticated")
        return user

    def _validate_char_id(char_id: str) -> None:
        if not _CHAR_ID_RE.fullmatch(char_id):
            raise HTTPException(400, "Invalid character ID format")

    def _index():
        """The shared character index, or None if it can't be built."""
        try:
            from services.atelier.bible_vector import get_character_index
            return get_character_index()
        except Exception as e:
            logger.debug("Atelier index unavailable: %s", e)
            return None

    def _sync_upsert(char: Dict[str, Any], owner: str) -> None:
        idx = _index()
        if idx is None:
            return
        try:
            idx.upsert(char, owner=owner)
        except Exception as e:
            logger.warning("Atelier index upsert failed for %s: %s", char.get("id"), e)

    def _sync_remove(char_id: str) -> None:
        idx = _index()
        if idx is None:
            return
        try:
            idx.remove(char_id)
        except Exception as e:
            logger.warning("Atelier index remove failed for %s: %s", char_id, e)

    # ------------------------------------------------------------------ CRUD

    @router.get("/characters")
    async def list_characters(request: Request):
        user = _require_user(request)
        return {"characters": store.list(user)}

    @router.post("/characters")
    async def create_character(body: CharacterCreate, request: Request):
        user = _require_user(request)
        try:
            char = store.create(user, body.model_dump())
        except ValueError as e:
            raise HTTPException(400, str(e))
        _sync_upsert(char, user)
        return char

    @router.get("/characters/{char_id}")
    async def get_character(char_id: str, request: Request):
        user = _require_user(request)
        _validate_char_id(char_id)
        char = store.get(user, char_id)
        if char is None:
            raise HTTPException(404, "Character not found")
        return char

    @router.patch("/characters/{char_id}")
    async def update_character(char_id: str, body: CharacterUpdate, request: Request):
        user = _require_user(request)
        _validate_char_id(char_id)
        # exclude_unset so a PATCH only touches the fields the client sent.
        patch = body.model_dump(exclude_unset=True)
        try:
            char = store.update(user, char_id, patch)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if char is None:
            raise HTTPException(404, "Character not found")
        _sync_upsert(char, user)
        return char

    @router.post("/characters/{char_id}/evolution")
    async def add_evolution(char_id: str, body: EvolutionEntry, request: Request):
        user = _require_user(request)
        _validate_char_id(char_id)
        try:
            char = store.append_evolution(user, char_id, note=body.note, date=body.date)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if char is None:
            raise HTTPException(404, "Character not found")
        _sync_upsert(char, user)
        return char

    @router.delete("/characters/{char_id}")
    async def delete_character(char_id: str, request: Request):
        user = _require_user(request)
        _validate_char_id(char_id)
        if not store.delete(user, char_id):
            raise HTTPException(404, "Character not found")
        _sync_remove(char_id)
        return {"deleted": True}

    # -------------------------------------------------------------- retrieval

    @router.get("/search")
    async def search_characters(request: Request, q: str, k: int = 5):
        user = _require_user(request)
        q = (q or "").strip()
        if not q:
            return {"results": []}
        idx = _index()
        hits = idx.search(q, owner=user, k=max(1, min(k, 20))) if idx else []
        # Hydrate each hit with its full bible (skip stale index rows).
        results = []
        for hit in hits:
            char = store.get(user, hit.get("char_id", ""))
            if char:
                results.append({**char, "score": hit.get("score")})
        return {"results": results, "index_healthy": bool(idx and idx.healthy)}

    @router.post("/compile")
    async def compile_character_prompt(body: CompileRequest, request: Request):
        user = _require_user(request)
        from src.atelier import compile_prompt

        char = None
        if body.character_id:
            _validate_char_id(body.character_id)
            char = store.get(user, body.character_id)
            if char is None:
                raise HTTPException(404, "Character not found")
        elif body.reference.strip():
            idx = _index()
            hits = idx.search(body.reference.strip(), owner=user, k=1) if idx else []
            if hits:
                char = store.get(user, hits[0].get("char_id", ""))
            if char is None:
                raise HTTPException(404, f"No character matched '{body.reference.strip()}'")
        else:
            raise HTTPException(400, "Provide a character_id or a reference to compile a prompt.")

        result = compile_prompt(char, scene=body.scene, extra_negative=body.extra_negative)
        return {"character": {"id": char["id"], "name": char["name"]}, **result}

    @router.post("/characters/{char_id}/generate")
    async def generate_for_character(char_id: str, body: GenerateForCharacterRequest, request: Request):
        """Compile the character's bible into a prompt and render it via the
        image backend, filing the result into a per-character Gallery album."""
        user = _require_user(request)
        _validate_char_id(char_id)
        from src.atelier import compile_prompt
        from src.settings import get_setting

        if not get_setting("image_gen_enabled", True):
            raise HTTPException(403, "Image generation is disabled by the administrator.")

        char = store.get(user, char_id)
        if char is None:
            raise HTTPException(404, "Character not found")

        compiled = compile_prompt(char, scene=body.scene, extra_negative=body.extra_negative)

        from services.imagegen.service import ImageGenService, ensure_album
        album_id = ensure_album(user, f"Atelier — {char['name']}")
        overrides = {}
        for key in ("width", "height", "seed"):
            val = getattr(body, key)
            if val is not None:
                overrides[key] = val
        try:
            images = await ImageGenService().generate(
                compiled["prompt"], compiled["negative_prompt"],
                owner=user, album_id=album_id, overrides=overrides,
            )
        except ValueError as e:
            raise HTTPException(400, str(e))
        except TimeoutError as e:
            raise HTTPException(504, str(e))
        except Exception as e:
            logger.error("Atelier generate failed for %s: %s", char_id, e, exc_info=True)
            raise HTTPException(502, f"Image generation failed: {e}")

        return {
            "character": {"id": char["id"], "name": char["name"]},
            "prompt": compiled["prompt"],
            "negative_prompt": compiled["negative_prompt"],
            "images": images,
        }

    @router.post("/reindex")
    async def reindex_characters(request: Request):
        """Rebuild the caller's bible embeddings (maintenance / post-Chroma-reset)."""
        user = _require_user(request)
        idx = _index()
        if idx is None or not idx.healthy:
            raise HTTPException(503, "Character index is unavailable")
        chars = store.list(user)
        for char in chars:
            idx.upsert(char, owner=user)
        return {"reindexed": len(chars)}

    return router

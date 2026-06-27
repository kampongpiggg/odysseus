"""
services/atelier/bible.py

CRUD for the character "bible" — the structured appearance records the Atelier
prompt compiler reads to keep a character on-model. Pure persistence over the
:class:`~core.database.Character` table (owner-scoped, ``SessionLocal``); the
ChromaDB index (:mod:`services.atelier.bible_vector`) and routes coordinate
re-embedding around these mutations so this module stays Chroma-free and easy
to test.

``bible_text`` renders a record to the canonical natural-language blob used both
for embedding (loose-reference retrieval) and as the descriptor source the
compiler assembles a prompt from.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Conventional descriptor keys, in the order they read most naturally in a
# rendered bible. Unknown keys are still kept/rendered, just after these.
DESCRIPTOR_KEYS = ("face", "hair", "build", "palette", "gear", "marks")


# ---------------------------------------------------------------------------
# Normalization — coerce loose API input into the stored JSON shape
# ---------------------------------------------------------------------------

def _clean_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _clean_descriptors(value: Any) -> Dict[str, str]:
    """Dict of ``{key: non-empty string}``; non-dict input yields ``{}``."""
    if not isinstance(value, dict):
        return {}
    out: Dict[str, str] = {}
    for key, val in value.items():
        k = _clean_str(key).lower()
        v = _clean_str(val)
        if k and v:
            out[k] = v
    return out


def _clean_keyword_list(value: Any) -> List[str]:
    """List of de-duped non-empty strings, order preserved."""
    if isinstance(value, str):
        value = [p for p in value.split(",")]
    if not isinstance(value, list):
        return []
    out: List[str] = []
    seen = set()
    for item in value:
        s = _clean_str(item)
        key = s.lower()
        if s and key not in seen:
            seen.add(key)
            out.append(s)
    return out


def _clean_evolution_log(value: Any) -> List[Dict[str, str]]:
    """List of ``{"date", "note"}`` entries; drops entries with no note."""
    if not isinstance(value, list):
        return []
    out: List[Dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        note = _clean_str(item.get("note"))
        if not note:
            continue
        out.append({"date": _clean_str(item.get("date")), "note": note})
    return out


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------

def character_to_dict(row) -> Dict[str, Any]:
    """Serialize a :class:`Character` row to a JSON-safe dict for the API."""
    return {
        "id": row.id,
        "name": row.name or "",
        "race": row.race or "",
        "char_class": row.char_class or "",
        "descriptors": dict(row.descriptors or {}),
        "personality": list(row.personality or []),
        "evolution_log": list(row.evolution_log or []),
        "ref_album_id": row.ref_album_id or None,
        "negative_prompt": row.negative_prompt or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def bible_text(char: Dict[str, Any]) -> str:
    """Render a character dict to the canonical natural-language bible blob.

    Used as the document we embed (so a loose reference like "the tiefling
    barbarian" retrieves the right record) and as the descriptor text the
    compiler assembles a prompt from. Deterministic and stable so re-embeds of
    an unchanged record produce identical text.
    """
    parts: List[str] = []
    name = _clean_str(char.get("name"))
    if name:
        parts.append(name)

    lineage = " ".join(p for p in (_clean_str(char.get("race")), _clean_str(char.get("char_class"))) if p)
    if lineage:
        parts.append(lineage)

    descriptors = char.get("descriptors") or {}
    if isinstance(descriptors, dict):
        ordered = [k for k in DESCRIPTOR_KEYS if descriptors.get(k)]
        ordered += [k for k in descriptors if k not in DESCRIPTOR_KEYS and descriptors.get(k)]
        for key in ordered:
            parts.append(f"{key}: {_clean_str(descriptors[key])}")

    personality = char.get("personality") or []
    if isinstance(personality, list) and personality:
        kw = ", ".join(_clean_str(p) for p in personality if _clean_str(p))
        if kw:
            parts.append(f"personality: {kw}")

    return ". ".join(parts)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

class BibleStore:
    """Owner-scoped CRUD over the :class:`Character` table.

    ``owner`` is normalized to ``None`` for the auth-disabled single-user case,
    matching the rest of the codebase. Reads/writes are confined to the caller's
    own rows; callers should treat a missing/foreign id as "not found".
    """

    def __init__(self, session_factory=None):
        # Injectable for tests; defaults to the app's SessionLocal.
        self._session_factory = session_factory

    def _session(self):
        if self._session_factory is not None:
            return self._session_factory()
        from core.database import SessionLocal
        return SessionLocal()

    @staticmethod
    def _owner(owner: str):
        return owner or None

    def list(self, owner: str) -> List[Dict[str, Any]]:
        from core.database import Character
        db = self._session()
        try:
            rows = (
                db.query(Character)
                .filter(Character.owner == self._owner(owner))
                .order_by(Character.name.asc())
                .all()
            )
            return [character_to_dict(r) for r in rows]
        finally:
            db.close()

    def get(self, owner: str, char_id: str) -> Optional[Dict[str, Any]]:
        from core.database import Character
        db = self._session()
        try:
            row = (
                db.query(Character)
                .filter(Character.owner == self._owner(owner), Character.id == char_id)
                .first()
            )
            return character_to_dict(row) if row else None
        finally:
            db.close()

    def create(self, owner: str, data: Dict[str, Any]) -> Dict[str, Any]:
        from core.database import Character
        name = _clean_str(data.get("name"))
        if not name:
            raise ValueError("Character name is required.")
        db = self._session()
        try:
            row = Character(
                id=uuid.uuid4().hex,
                owner=self._owner(owner),
                name=name,
                race=_clean_str(data.get("race")),
                char_class=_clean_str(data.get("char_class")),
                descriptors=_clean_descriptors(data.get("descriptors")),
                personality=_clean_keyword_list(data.get("personality")),
                evolution_log=_clean_evolution_log(data.get("evolution_log")),
                ref_album_id=_clean_str(data.get("ref_album_id")) or None,
                negative_prompt=_clean_str(data.get("negative_prompt")),
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return character_to_dict(row)
        finally:
            db.close()

    def update(self, owner: str, char_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Patch-update: only keys present in ``data`` are written."""
        from core.database import Character
        db = self._session()
        try:
            row = (
                db.query(Character)
                .filter(Character.owner == self._owner(owner), Character.id == char_id)
                .first()
            )
            if row is None:
                return None
            if "name" in data:
                name = _clean_str(data.get("name"))
                if not name:
                    raise ValueError("Character name cannot be empty.")
                row.name = name
            if "race" in data:
                row.race = _clean_str(data.get("race"))
            if "char_class" in data:
                row.char_class = _clean_str(data.get("char_class"))
            if "descriptors" in data:
                row.descriptors = _clean_descriptors(data.get("descriptors"))
            if "personality" in data:
                row.personality = _clean_keyword_list(data.get("personality"))
            if "evolution_log" in data:
                row.evolution_log = _clean_evolution_log(data.get("evolution_log"))
            if "ref_album_id" in data:
                row.ref_album_id = _clean_str(data.get("ref_album_id")) or None
            if "negative_prompt" in data:
                row.negative_prompt = _clean_str(data.get("negative_prompt"))
            db.commit()
            db.refresh(row)
            return character_to_dict(row)
        finally:
            db.close()

    def append_evolution(self, owner: str, char_id: str, note: str, date: str = "") -> Optional[Dict[str, Any]]:
        """Append a dated appearance change to the evolution log."""
        from core.database import Character
        note = _clean_str(note)
        if not note:
            raise ValueError("Evolution note is required.")
        db = self._session()
        try:
            row = (
                db.query(Character)
                .filter(Character.owner == self._owner(owner), Character.id == char_id)
                .first()
            )
            if row is None:
                return None
            # Reassign (not .append) so SQLAlchemy's JSON column detects the change.
            row.evolution_log = list(row.evolution_log or []) + [{"date": _clean_str(date), "note": note}]
            db.commit()
            db.refresh(row)
            return character_to_dict(row)
        finally:
            db.close()

    def delete(self, owner: str, char_id: str) -> bool:
        from core.database import Character
        db = self._session()
        try:
            row = (
                db.query(Character)
                .filter(Character.owner == self._owner(owner), Character.id == char_id)
                .first()
            )
            if row is None:
                return False
            db.delete(row)
            db.commit()
            return True
        finally:
            db.close()

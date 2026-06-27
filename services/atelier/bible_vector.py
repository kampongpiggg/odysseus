"""
services/atelier/bible_vector.py

ChromaDB index over character bibles in a dedicated collection
(``odysseus_atelier_*``) so the prompt compiler can resolve a loose reference
("the tiefling barbarian", "Karlach") to the right :class:`Character`. Reuses the
embedding-lane stack (:mod:`src.embedding_lanes`) like :class:`VaultIndex` and
:class:`MemoryVectorStore`.

Degrades gracefully: if ChromaDB is unreachable the index is unhealthy and every
operation is a no-op, so bible CRUD keeps working without retrieval.

Documents are owner-tagged in metadata and ``search`` filters by owner, so a
loose reference never resolves across users.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional

from src.embedding_lanes import build_embedding_lanes, dedupe_results, lane_count, query_lanes

logger = logging.getLogger(__name__)

COLLECTION_BASE = "odysseus_atelier"


def _doc_id(char_id: str) -> str:
    return f"char_{char_id}"


class CharacterIndex:
    """Vector index over character bibles for loose-reference retrieval."""

    def __init__(self) -> None:
        self._lanes = []
        self._healthy = False
        try:
            self._lanes = build_embedding_lanes(COLLECTION_BASE)
            self._healthy = bool(self._lanes)
        except Exception as e:
            logger.warning("CharacterIndex init failed (Chroma unavailable?): %s", e)

    @property
    def healthy(self) -> bool:
        return self._healthy and bool(self._lanes)

    def count(self) -> int:
        return lane_count(self._lanes)

    def upsert(self, char: Dict[str, Any], owner: str) -> None:
        """Add/replace the embedding for one character. No-op if unhealthy."""
        if not self.healthy:
            return
        from services.atelier.bible import bible_text

        char_id = char.get("id")
        text = bible_text(char)
        if not char_id or not text.strip():
            return
        doc_id = _doc_id(char_id)
        meta = {"char_id": char_id, "owner": owner or "", "name": char.get("name", "")}
        for lane in self._lanes:
            try:
                lane.collection.delete(ids=[doc_id])
                lane.collection.add(
                    ids=[doc_id],
                    embeddings=lane.encode([text]),
                    documents=[text],
                    metadatas=[meta],
                )
            except Exception as e:
                logger.warning("CharacterIndex upsert failed in %s lane for %s: %s", lane.name, char_id, e)

    def remove(self, char_id: str) -> None:
        if not self.healthy or not char_id:
            return
        doc_id = _doc_id(char_id)
        for lane in self._lanes:
            try:
                lane.collection.delete(ids=[doc_id])
            except Exception as e:
                logger.warning("CharacterIndex remove failed in %s lane for %s: %s", lane.name, char_id, e)

    def search(self, query: str, owner: str, k: int = 5) -> List[Dict[str, Any]]:
        """Return ``[{char_id, name, score}]`` best-matching the reference, scoped
        to ``owner``. Empty list if unhealthy or no match."""
        if not self.healthy or not query or not isinstance(query, str):
            return []
        out: List[Dict[str, Any]] = []
        try:
            for lane, results in query_lanes(
                self._lanes,
                query,
                n_results=lambda lane: min(max(k, 10), lane.count()),
                where={"owner": owner or ""},
                include=["metadatas", "distances"],
            ):
                for idx in range(len(results["ids"][0])):
                    meta = results["metadatas"][0][idx] or {}
                    distance = results["distances"][0][idx]
                    out.append({
                        "char_id": meta.get("char_id", ""),
                        "name": meta.get("name", ""),
                        "score": round(1.0 - distance, 4),
                        "embedding_lane": lane.name,
                    })
        except Exception as e:
            logger.warning("CharacterIndex search failed: %s", e)
            return []
        out.sort(key=lambda r: r["score"], reverse=True)
        return dedupe_results(out, id_key="char_id", limit=k)

    def reindex_all(self, characters: List[Dict[str, Any]]) -> int:
        """Best-effort rebuild from a list of character dicts (each carrying an
        ``owner``). Returns the number embedded."""
        if not self.healthy:
            return 0
        n = 0
        for char in characters:
            self.upsert(char, owner=char.get("owner", ""))
            n += 1
        return n


# --- Lazy process-local singleton (mirrors src.rag_singleton) --------------

_index: Optional[CharacterIndex] = None
_lock = threading.Lock()


def get_character_index() -> CharacterIndex:
    """Return the shared :class:`CharacterIndex`, building it on first use so a
    missing/slow Chroma never blocks app startup."""
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                _index = CharacterIndex()
    return _index

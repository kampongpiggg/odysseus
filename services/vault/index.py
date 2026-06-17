"""
services/vault/index.py

Vector index for the vault, in its **own** Chroma collection (``odysseus_vault_*``)
so it never mixes with the personal-docs RAG (``odysseus_rag_*``). Reuses the
embedding-lane stack from ``src/embedding_lanes.py`` rather than duplicating it —
this is a focused sibling of ``VectorRAG`` tuned for Obsidian notes.

Degrades gracefully: if ChromaDB is unreachable the index is simply unhealthy and
search/index become no-ops; the scanner, wiki map, and writer keep working.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Dict, List, Optional

from src.embedding_lanes import build_embedding_lanes, dedupe_results, lane_count, query_lanes
from services.vault.scanner import Note

logger = logging.getLogger(__name__)

COLLECTION_BASE = "odysseus_vault"
VECTOR_WEIGHT = 0.7
KEYWORD_WEIGHT = 0.3

_HEADING_LINE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def _doc_id(rel_path: str, chunk_id: int) -> str:
    digest = hashlib.sha256(f"{rel_path}:{chunk_id}".encode("utf-8")).hexdigest()[:16]
    return f"vault_{digest}"


def chunk_markdown(body: str, max_chars: int = 1500) -> List[tuple]:
    """Heading-aware chunks: split on ATX headings, then size-cap. ``[(heading, text)]``."""
    sections: List[tuple] = []
    cur_heading = ""
    cur: List[str] = []
    for line in body.split("\n"):
        m = _HEADING_LINE.match(line)
        if m:
            if cur:
                sections.append((cur_heading, "\n".join(cur).strip()))
                cur = []
            cur_heading = m.group(2).strip()
        cur.append(line)
    if cur:
        sections.append((cur_heading, "\n".join(cur).strip()))

    chunks: List[tuple] = []
    for heading, text in sections:
        if not text.strip():
            continue
        if len(text) <= max_chars:
            chunks.append((heading, text))
        else:
            for i in range(0, len(text), max_chars):
                chunks.append((heading, text[i:i + max_chars]))
    if not chunks and body.strip():
        chunks.append(("", body.strip()))
    return chunks


class VaultIndex:
    """Hybrid (vector + keyword) index over vault notes in a dedicated collection."""

    def __init__(self) -> None:
        self._lanes = []
        self._healthy = False
        try:
            self._lanes = build_embedding_lanes(COLLECTION_BASE)
            self._healthy = bool(self._lanes)
        except Exception as e:
            logger.warning("VaultIndex init failed (Chroma unavailable?): %s", e)

    @property
    def healthy(self) -> bool:
        return self._healthy and bool(self._lanes)

    def count(self) -> int:
        return lane_count(self._lanes)

    # ------------------------------------------------------------------
    # Indexing
    # ------------------------------------------------------------------

    def _note_chunks(self, note: Note) -> List[tuple]:
        """Return ``[(doc_id, text, metadata), ...]`` for a note."""
        out = []
        for chunk_id, (heading, text) in enumerate(chunk_markdown(note.body)):
            meta = {
                "vault_path": note.rel_path,
                "title": note.title,
                "entity_type": note.entity_type,
                "area": note.area,
                "aliases": "; ".join(note.aliases),
                "heading": heading,
                "chunk_id": chunk_id,
                "is_dm": bool(note.is_dm),
                "mtime": float(note.mtime),
            }
            out.append((_doc_id(note.rel_path, chunk_id), text, meta))
        return out

    def index_notes(self, notes: List[Note]) -> int:
        """Add/replace chunks for *notes*. Returns chunks written. No-op if unhealthy."""
        if not self.healthy:
            return 0
        written = 0
        for note in notes:
            rows = self._note_chunks(note)
            if not rows:
                continue
            ids = [r[0] for r in rows]
            docs = [r[1] for r in rows]
            metas = [r[2] for r in rows]
            for lane in self._lanes:
                try:
                    # Replace any prior chunks for these ids so edits don't duplicate.
                    lane.collection.delete(ids=ids)
                    lane.collection.add(ids=ids, embeddings=lane.encode(docs), documents=docs, metadatas=metas)
                except Exception as e:
                    logger.warning("VaultIndex add failed in %s lane for %s: %s", lane.name, note.rel_path, e)
            written += len(rows)
        return written

    def delete_by_vault_path(self, vault_path: str) -> None:
        if not self.healthy:
            return
        for lane in self._lanes:
            try:
                lane.collection.delete(where={"vault_path": vault_path})
            except Exception as e:
                logger.warning("VaultIndex delete failed in %s lane for %s: %s", lane.name, vault_path, e)

    def clear(self) -> None:
        """Drop and rebuild the vault collections empty (prunes removed notes)."""
        try:
            from src.chroma_client import get_chroma_client
            from src.embedding_lanes import LANE_CUSTOM, LANE_FASTEMBED, collection_name

            client = get_chroma_client()
            for name in (
                collection_name(COLLECTION_BASE, LANE_CUSTOM),
                collection_name(COLLECTION_BASE, LANE_FASTEMBED),
                COLLECTION_BASE,
            ):
                try:
                    client.delete_collection(name)
                except Exception:
                    pass
            self._lanes = build_embedding_lanes(COLLECTION_BASE)
            self._healthy = bool(self._lanes)
        except Exception as e:
            logger.warning("VaultIndex clear failed: %s", e)
            self._healthy = False

    def reindex_all(self, notes: List[Note]) -> int:
        """Full rebuild: clear the collection, then index every note."""
        self.clear()
        return self.index_notes(notes)

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(self, query: str, k: int = 5, include_dm: bool = False) -> List[Dict[str, Any]]:
        """Hybrid search. By default DM-only chunks are excluded (player-facing)."""
        if not self.healthy or not query or not isinstance(query, str):
            return []
        where = None if include_dm else {"is_dm": False}
        query_words = set(query.lower().split())
        candidates: List[Dict[str, Any]] = []
        try:
            for lane, results in query_lanes(
                self._lanes,
                query,
                n_results=lambda lane: min(max(k, 20), lane.count()),
                where=where,
                include=["documents", "metadatas", "distances"],
                raise_if_all_failed=True,
            ):
                for idx in range(len(results["ids"][0])):
                    distance = results["distances"][0][idx]
                    doc_text = results["documents"][0][idx]
                    vector_sim = 1.0 - distance
                    doc_words = set(doc_text.lower().split())
                    keyword_score = (len(query_words & doc_words) / len(query_words)) if query_words else 0.0
                    candidates.append({
                        "id": results["ids"][0][idx],
                        "document": doc_text,
                        "metadata": results["metadatas"][0][idx],
                        "similarity": round(VECTOR_WEIGHT * vector_sim + KEYWORD_WEIGHT * keyword_score, 4),
                        "embedding_lane": lane.name,
                    })
        except Exception as e:
            logger.error("VaultIndex search failed: %s", e)
            return []

        candidates.sort(key=lambda c: c["similarity"], reverse=True)
        return dedupe_results(candidates, limit=k)

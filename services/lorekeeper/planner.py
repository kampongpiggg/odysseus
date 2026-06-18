"""
services/lorekeeper/planner.py

Stage 2 of the Lorekeeper pipeline: turn extracted entities into concrete *edit
plans* by studying the vault. For each entity it answers:

  - Does an article already exist?  -> append a new section, else write a new one.
  - What folder/type does it belong to?
  - Which existing notes should the article link to?
  - What do same-type articles look like (style exemplars)?

Pure, synchronous, and LLM-free: it reads the already-built ``WikiMap`` and the
(optional) ``VaultIndex``. No network, no model call — easy to unit-test.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional

from services.lorekeeper.extract import ExtractedEntity
from services.vault.scanner import Note

logger = logging.getLogger(__name__)

# Keep prompts small — the target rig is an 8GB-VRAM local model, so a handful of
# short exemplars beats stuffing whole articles.
_MAX_EXEMPLARS = 2
_EXEMPLAR_CHARS = 1200
_MAX_RELATED = 6


@dataclass
class RelatedNote:
    rel_path: str
    title: str


@dataclass
class EditPlan:
    """How to realise one entity as a vault edit."""

    entity: ExtractedEntity
    mode: str                              # "new" | "append"
    entity_type: str = ""                  # reconciled folder leaf (e.g. "People")
    target_path: Optional[str] = None      # existing note rel_path when appending
    existing_title: str = ""
    existing_body: str = ""                # current article body (append context)
    dest_hint: str = ""                    # suggested folder for a new note
    related: List[RelatedNote] = field(default_factory=list)
    exemplars: List[str] = field(default_factory=list)

    @property
    def link_targets(self) -> List[str]:
        """Names the generator is allowed to wikilink (related notes by title)."""
        return [r.title for r in self.related]


def _type_folders(wikimap) -> dict:
    """Map entity_type -> most common parent folder path among player-facing notes.

    Lets a new article suggest a sensible home (e.g. ``2. The World/People``)
    instead of guessing, by mirroring where same-type notes already live.
    """
    buckets: dict = {}
    for note in wikimap.by_path.values():
        if note.is_dm or not note.entity_type:
            continue
        parent = note.rel_path.rsplit("/", 1)[0] if "/" in note.rel_path else ""
        buckets.setdefault(note.entity_type, Counter())[parent] += 1
    return {etype: counts.most_common(1)[0][0] for etype, counts in buckets.items() if counts}


def _resolve_existing(entity: ExtractedEntity, wikimap) -> Optional[str]:
    """Resolve an entity to an existing note rel_path via name, then aliases."""
    for candidate in (entity.name, *entity.aliases):
        path = wikimap.resolve_name(candidate)
        if path:
            return path
    return None


def _reconcile_type(entity: ExtractedEntity, existing: Optional[Note], type_folders: dict) -> str:
    """Pick the folder-leaf type: the existing note's, else the extracted hint
    matched (case-insensitively) to a folder that actually exists, else the hint."""
    if existing is not None and existing.entity_type:
        return existing.entity_type
    hint = entity.entity_type
    if not hint:
        return ""
    for etype in type_folders:
        if etype.lower() == hint.lower():
            return etype
    return hint


def _gather_related(entity: ExtractedEntity, index, exclude: Optional[str]) -> List[RelatedNote]:
    """Top vault notes related to the entity, for cross-linking. Player-facing
    only (the index already excludes DM chunks by default)."""
    if index is None or not getattr(index, "healthy", False):
        return []
    query = entity.name
    if entity.summary:
        query = f"{entity.name}. {entity.summary}"
    seen: set = set()
    related: List[RelatedNote] = []
    try:
        hits = index.search(query, k=_MAX_RELATED + 2)
    except Exception as e:  # search is best-effort; never break planning
        logger.debug("planner related search failed for %s: %s", entity.name, e)
        return []
    for hit in hits:
        meta = hit.get("metadata") or {}
        path = meta.get("vault_path")
        if not path or path == exclude or path in seen:
            continue
        seen.add(path)
        related.append(RelatedNote(rel_path=path, title=meta.get("title") or path))
        if len(related) >= _MAX_RELATED:
            break
    return related


def _gather_exemplars(entity_type: str, wikimap, exclude: Optional[str]) -> List[str]:
    """A couple of same-type, player-facing article bodies to anchor house style."""
    if not entity_type:
        return []
    out: List[str] = []
    for note in wikimap.by_path.values():
        if note.is_dm or note.entity_type != entity_type or note.rel_path == exclude:
            continue
        body = (note.body or "").strip()
        if not body:
            continue
        out.append(body[:_EXEMPLAR_CHARS])
        if len(out) >= _MAX_EXEMPLARS:
            break
    return out


def plan_edits(entities: List[ExtractedEntity], wikimap, index=None) -> List[EditPlan]:
    """Build an :class:`EditPlan` per entity from the vault's current state."""
    type_folders = _type_folders(wikimap)
    plans: List[EditPlan] = []
    for entity in entities:
        target_path = _resolve_existing(entity, wikimap)
        existing = wikimap.by_path.get(target_path) if target_path else None
        entity_type = _reconcile_type(entity, existing, type_folders)

        plan = EditPlan(
            entity=entity,
            mode="append" if existing is not None else "new",
            entity_type=entity_type,
            target_path=target_path,
            existing_title=existing.title if existing else "",
            existing_body=(existing.body or "").strip() if existing else "",
            dest_hint=("" if existing else type_folders.get(entity_type, "")),
            related=_gather_related(entity, index, exclude=target_path),
            exemplars=_gather_exemplars(entity_type, wikimap, exclude=target_path),
        )
        plans.append(plan)

    appends = sum(1 for p in plans if p.mode == "append")
    logger.info("Lorekeeper plan: %d entities -> %d append, %d new",
                len(plans), appends, len(plans) - appends)
    return plans

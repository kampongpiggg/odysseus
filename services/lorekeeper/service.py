"""
services/lorekeeper/service.py

The Lorekeeper orchestrator: paste a Homebrewery recap, study the vault, and write
Wikipedia-style draft articles into ``<vault>/_inbox/`` — never touching existing
notes (the writer enforces that). Ties together the four stages:

    clean_recap → extract_entities → plan_edits → generate_draft → write_draft

and records each entity↔note mapping in the ``LoreEntity`` table so resolution
improves across sessions.

The LLM is injected as an async ``llm(messages) -> str`` (see :func:`make_llm`),
keeping the orchestration endpoint-agnostic and testable with a stub model.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional

from services.lorekeeper.cleaner import clean_recap
from services.lorekeeper.extract import ExtractedEntity, extract_entities
from services.lorekeeper.generator import finalize_body, generate_draft
from services.lorekeeper.planner import PriorDraft, plan_edits
from services.vault.index import VaultIndex
from services.vault.paths import get_vault_path, validate_vault_path
from services.vault.wikimap import WikiMap
from services.vault.writer import append_to_draft, write_draft

logger = logging.getLogger(__name__)

LLM = Callable[[List[Dict[str, str]]], Awaitable[str]]
Progress = Callable[[dict], None]


@dataclass
class DraftResult:
    title: str
    mode: str                 # "new" | "append"
    vault_path: str           # rel path of the written draft inside _inbox/
    entity_type: str = ""
    appends_to: Optional[str] = None


@dataclass
class RunResult:
    drafts: List[DraftResult] = field(default_factory=list)
    entity_count: int = 0
    note_count: int = 0       # notes studied in the vault
    message: str = ""


def make_llm(owner: str = "") -> LLM:
    """Build the injected LLM callable from settings.

    Resolves the ``lorekeeper`` endpoint, cascading through utility → default
    inside ``resolve_endpoint``. Raises if nothing is configured.
    """
    from src.endpoint_resolver import resolve_endpoint
    from src.llm_core import llm_call_async

    url, model, headers = resolve_endpoint("lorekeeper", owner=owner or None)
    if not url:
        raise RuntimeError("No LLM endpoint configured for Lorekeeper (set one in Settings).")

    async def _llm(messages: List[Dict[str, str]]) -> str:
        return await llm_call_async(url, model, messages, headers=headers)

    return _llm


class LorekeeperService:
    """Recap → vault draft articles."""

    def __init__(self, llm: LLM):
        self.llm = llm

    async def run(
        self,
        recap_md: str,
        vault_root: Optional[str] = None,
        owner: str = "",
        session_label: str = "",
        progress: Optional[Progress] = None,
    ) -> RunResult:
        def _emit(phase: str, message: str, current: int = 0, total: int = 0) -> None:
            if progress:
                try:
                    progress({"phase": phase, "message": message, "current": current, "total": total})
                except Exception:
                    logger.debug("progress callback raised", exc_info=True)

        vault_root = (vault_root or get_vault_path() or "").strip()
        ok, reason = validate_vault_path(vault_root)
        if not ok:
            raise ValueError(f"Vault not usable: {reason}")

        _emit("cleaning", "Cleaning recap")
        recap = clean_recap(recap_md)
        if not recap.strip():
            return RunResult(message="Recap was empty after cleaning.")

        # Study the vault first, so extraction can canonicalize entities against
        # the names that already exist (better append-vs-new + linking).
        _emit("studying", "Studying the vault")
        wikimap, index = await asyncio.to_thread(self._load_vault, vault_root)
        note_count = len(wikimap.by_path)
        known_names = self._known_names(wikimap)

        _emit("extracting", "Identifying entities")
        entities: List[ExtractedEntity] = await extract_entities(recap, self.llm, known_names)
        if not entities:
            return RunResult(message="No article-worthy entities found in the recap.")

        # Look up which entities already have an _inbox/ draft from earlier
        # sessions, so repeated pastes accrete into the same file (existence-
        # checked: a deleted/published draft falls back to a fresh write).
        prior_drafts = await asyncio.to_thread(self._load_prior_drafts, owner, entities, vault_root)
        plans = plan_edits(entities, wikimap, index, prior_drafts=prior_drafts)

        # Style guidance: generation abides by the user's distilled house-style
        # rules from the Brain (Learn Writing Style). Only if none exist does it
        # reuse the raw corpus — and then CACHE-ONLY (allow_fetch=False): a run
        # never pulls fresh articles from the web. Both are best-effort; a miss
        # leaves the vault's own exemplars.
        style_rules: List[str] = []
        style_refs = []
        try:
            from services.lorekeeper.style_learn import load_style_rules
            style_rules = await asyncio.to_thread(load_style_rules, owner)
        except Exception as e:
            logger.info("Lorekeeper: style rules unavailable: %s", e)
        if not style_rules:
            try:
                from services.lorekeeper.style_corpus import get_style_exemplars
                style_refs = await asyncio.to_thread(
                    lambda: get_style_exemplars(allow_fetch=False)
                )
            except Exception as e:
                logger.info("Lorekeeper: style corpus unavailable: %s", e)

        drafts: List[DraftResult] = []
        total = len(plans)
        for i, plan in enumerate(plans, 1):
            _emit("drafting", f"Drafting {plan.entity.name}", current=i, total=total)
            try:
                draft = await generate_draft(plan, self.llm, session_label=session_label,
                                             style_refs=style_refs, style_rules=style_rules)
                if not draft.body.strip():
                    logger.warning("Lorekeeper: empty draft for %s, skipping", plan.entity.name)
                    continue
                body = finalize_body(draft, wikimap)
                if plan.inbox_path and os.path.isfile(os.path.join(vault_root, plan.inbox_path)):
                    # Accrete this session's section into the entity's existing draft.
                    vault_path = await asyncio.to_thread(
                        append_to_draft, vault_root, plan.inbox_path, body
                    )
                else:
                    # First time for this entity (new seed, or first additions file).
                    vault_path = await asyncio.to_thread(
                        write_draft, vault_root, draft.filename, body, draft.frontmatter
                    )
                drafts.append(DraftResult(
                    title=draft.title,
                    mode=draft.mode,
                    vault_path=vault_path,
                    entity_type=draft.entity_type,
                    appends_to=draft.target_path,
                ))
                await asyncio.to_thread(
                    self._record_entity, owner, plan.entity,
                    plan.target_path, vault_path, session_label,
                )
            except Exception as e:
                logger.error("Lorekeeper draft failed for %s: %s", plan.entity.name, e, exc_info=True)
                continue

        _emit("done", f"Wrote {len(drafts)} draft(s)", current=total, total=total)
        return RunResult(
            drafts=drafts,
            entity_count=len(entities),
            note_count=note_count,
            message=f"Wrote {len(drafts)} draft(s) to _inbox/ from {len(entities)} entities.",
        )

    # ------------------------------------------------------------------
    # Helpers (run off the event loop via asyncio.to_thread)
    # ------------------------------------------------------------------

    @staticmethod
    def _load_vault(vault_root: str):
        wikimap = WikiMap.build(vault_root)
        index = VaultIndex()  # unhealthy (no-op) if Chroma is unreachable
        return wikimap, index

    @staticmethod
    def _known_names(wikimap) -> List[str]:
        """Existing player-facing article titles + aliases, for the extractor's
        canonicalization hint. DM-only notes are excluded so they never leak."""
        names: List[str] = []
        seen: set = set()
        for note in wikimap.by_path.values():
            if note.is_dm:
                continue
            for candidate in (note.title, *note.aliases):
                key = (candidate or "").strip().lower()
                if key and key not in seen:
                    seen.add(key)
                    names.append(candidate.strip())
        return names

    @staticmethod
    def _load_prior_drafts(owner: str, entities: List[ExtractedEntity], vault_root: str) -> Dict[str, PriorDraft]:
        """Map lowercased name/alias → :class:`PriorDraft` for entities in this
        recap that already have an ``_inbox/`` draft (per the ``LoreEntity``
        registry). Existence-checked, so a draft the user deleted or published is
        ignored and the entity falls back to a fresh write. Best-effort: any
        failure (incl. an unconfigured/mock DB) yields ``{}``."""
        out: Dict[str, PriorDraft] = {}
        try:
            from core.database import LoreEntity, SessionLocal

            wanted = {
                (n or "").strip().lower()
                for e in entities for n in (e.name, *e.aliases)
                if (n or "").strip()
            }
            if not wanted:
                return out

            db = SessionLocal()
            try:
                rows = db.query(LoreEntity).filter(LoreEntity.owner == (owner or None)).all()
            finally:
                db.close()

            for row in rows:
                draft_path = getattr(row, "draft_path", None)
                if not draft_path:
                    continue
                abs_path = os.path.join(vault_root, draft_path.replace("/", os.sep))
                if not os.path.isfile(abs_path):
                    continue  # stale pointer (deleted/published) → self-heal to new
                keys = {(row.name or "").strip().lower()}
                keys.update((a or "").strip().lower() for a in (row.aliases or []))
                keys.discard("")
                if not (keys & wanted):
                    continue
                try:
                    with open(abs_path, encoding="utf-8") as fh:
                        body = fh.read()
                except OSError:
                    continue
                pd = PriorDraft(draft_path=draft_path, body=body, title=row.name or "")
                for k in keys:
                    out[k] = pd
        except Exception as e:
            logger.debug("Lorekeeper prior-draft load failed: %s", e)
            return {}
        return out

    @staticmethod
    def _record_entity(
        owner: str,
        entity: ExtractedEntity,
        published_path: Optional[str],
        draft_path: Optional[str],
        session_label: str,
    ) -> None:
        """Upsert the entity registry; best-effort (never breaks a run).

        ``published_path`` is the live vault note (may be ``None``); ``draft_path``
        is the ``_inbox/`` file we accrete into. They are tracked separately so the
        next paste can find the draft even once a published article exists."""
        from core.database import LoreEntity, SessionLocal

        db = SessionLocal()
        try:
            row = (
                db.query(LoreEntity)
                .filter(LoreEntity.owner == (owner or None), LoreEntity.name == entity.name)
                .first()
            )
            if row is None:
                row = LoreEntity(
                    id=uuid.uuid4().hex,
                    owner=owner or None,
                    name=entity.name,
                )
                db.add(row)
            if entity.entity_type:
                row.entity_type = entity.entity_type
            if entity.aliases:
                row.aliases = list(entity.aliases)
            if published_path:
                row.vault_note_path = published_path
            if draft_path:
                row.draft_path = draft_path
            if session_label:
                row.last_session = session_label
            db.commit()
        except Exception as e:
            db.rollback()
            logger.debug("LoreEntity upsert failed for %s: %s", entity.name, e)
        finally:
            db.close()

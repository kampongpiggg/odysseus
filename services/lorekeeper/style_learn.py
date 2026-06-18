"""
services/lorekeeper/style_learn.py

"Learn Writing Style": distil the three style sources (the Obsidian vault, the
Critical Role wiki, and Wikipedia) into a handful of concise, reusable style
RULES and store them in the Brain as editable ``style`` memories. The Lorekeeper
generator then reads those rules as explicit guidance, so the Brain becomes the
curated source of the house writing voice.

Scope: ``style`` memories are Lorekeeper-only — they are deliberately NOT added to
the memory vector index, and the chat-context ranker excludes the ``style``
category, so they never surface in unrelated conversations.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

LLM = Callable[[List[Dict[str, str]]], Awaitable[str]]

STYLE_CATEGORY = "style"
STYLE_SOURCE = "style"
_VAULT_EXEMPLARS = 2
_VAULT_EXEMPLAR_CHARS = 1400


def load_style_rules(owner: Optional[str]) -> List[str]:
    """Return the owner's distilled style-rule texts from the Brain (``style``
    category). Best-effort: any failure yields ``[]`` so generation never breaks."""
    try:
        from core.constants import DATA_DIR
        from src.memory import MemoryManager

        mems = MemoryManager(DATA_DIR).load(owner=owner)
        return [
            (m.get("text") or "").strip()
            for m in mems
            if m.get("category") == STYLE_CATEGORY and (m.get("text") or "").strip()
        ]
    except Exception as e:
        logger.info("load_style_rules failed: %s", e)
        return []


def _gather_vault_exemplars(vault_root: Optional[str]) -> List[Dict[str, str]]:
    if not vault_root:
        return []
    try:
        from services.vault.scanner import scan_vault

        notes = [n for n in scan_vault(vault_root) if not n.is_dm and (n.body or "").strip()]
        notes.sort(key=lambda n: len(n.body or ""), reverse=True)
        return [
            {"source": "vault", "title": n.title, "text": (n.body or "")[:_VAULT_EXEMPLAR_CHARS]}
            for n in notes[:_VAULT_EXEMPLARS]
        ]
    except Exception as e:
        logger.info("style learn: vault exemplar gather failed: %s", e)
        return []


async def learn_style_to_brain(
    llm: LLM,
    memory_manager,
    memory_vector=None,
    owner: Optional[str] = None,
    vault_root: Optional[str] = None,
    max_rules: int = 6,
) -> Dict[str, object]:
    """Fetch the three style sources, distil rules, and save new ones to the Brain.

    Returns ``{"added": int, "rules": [...]}``. Existing identical style rules are
    skipped (re-running is idempotent). Never raises.
    """
    from services.lorekeeper.style_corpus import distill_style_rules, get_style_exemplars

    # External corpus (cached/network) off the event loop; plus house-style vault
    # exemplars so the rules reflect all three sources.
    exemplars: List[Dict[str, str]] = []
    try:
        exemplars += await asyncio.to_thread(get_style_exemplars, 2, 2)
    except Exception as e:
        logger.info("style learn: external corpus unavailable: %s", e)
    exemplars += await asyncio.to_thread(_gather_vault_exemplars, vault_root)

    rules = await distill_style_rules(llm, exemplars, max_rules=max_rules)
    if not rules:
        return {"added": 0, "rules": []}

    existing = memory_manager.load_all()
    mine = [e for e in existing if (e.get("owner") == owner or e.get("owner") is None)] if owner else existing
    have = {(e.get("text", "") or "").strip().lower() for e in mine if e.get("category") == STYLE_CATEGORY}

    added = 0
    for rule in rules:
        if rule.lower() in have:
            continue
        entry = memory_manager.add_entry(rule, source=STYLE_SOURCE, category=STYLE_CATEGORY, owner=owner)
        entry["style_scope"] = "lorekeeper"   # documents the Lorekeeper-only intent
        existing.append(entry)
        have.add(rule.lower())
        added += 1
        # Intentionally NOT added to memory_vector: keeps style rules out of
        # general chat vector recall (the chat ranker also excludes the category).

    if added:
        memory_manager.save(existing)
        try:
            from src.event_bus import fire_event
            for _ in range(added):
                fire_event("memory_added", owner)
        except Exception:
            logger.debug("style learn: memory_added dispatch failed", exc_info=True)
        logger.info("Style→Brain: added %d style rules", added)

    return {"added": added, "rules": rules}

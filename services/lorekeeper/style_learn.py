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
_VAULT_EXEMPLAR_CHARS = 1400


def _source_mix(vault_count: int) -> tuple:
    """How many exemplars to draw from each source given the vault's size, as
    ``(n_vault, n_fandom, n_wikipedia)``.

    The idea: Critical Role + Wikipedia are *bootstrap* references. As the vault
    grows its own house voice, the style should come more and more from the vault
    and less and less from the external sources — until a mature vault uses its
    own articles only.
    """
    n_vault = max(2, min(8, 2 + vault_count // 10))   # grows with the vault, capped
    if vault_count < 10:
        n_fandom, n_wiki = 2, 2                         # small vault: lean on externals
    elif vault_count < 30:
        n_fandom, n_wiki = 1, 1
    elif vault_count < 80:
        n_fandom, n_wiki = 1, 0
    else:
        n_fandom, n_wiki = 0, 0                         # mature vault: house style only
    return n_vault, n_fandom, n_wiki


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


def _scan_player_notes(vault_root: Optional[str]) -> list:
    """Player-facing notes that have a body, longest first (richest style refs)."""
    if not vault_root:
        return []
    try:
        from services.vault.scanner import scan_vault

        notes = [n for n in scan_vault(vault_root) if not n.is_dm and (n.body or "").strip()]
        notes.sort(key=lambda n: len(n.body or ""), reverse=True)
        return notes
    except Exception as e:
        logger.info("style learn: vault scan failed: %s", e)
        return []


def _vault_exemplars(notes: list, n: int) -> List[Dict[str, str]]:
    return [
        {"source": "vault", "title": nt.title, "text": (nt.body or "")[:_VAULT_EXEMPLAR_CHARS]}
        for nt in notes[:max(0, n)]
    ]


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

    # Scan the vault once; the source mix scales with its size so the style learns
    # MORE from the vault and LESS from fandom/Wikipedia as the house voice matures.
    vault_notes = await asyncio.to_thread(_scan_player_notes, vault_root)
    n_vault, n_fandom, n_wiki = _source_mix(len(vault_notes))

    exemplars: List[Dict[str, str]] = _vault_exemplars(vault_notes, n_vault)
    if n_fandom or n_wiki:
        try:
            exemplars += await asyncio.to_thread(get_style_exemplars, n_fandom, n_wiki)
        except Exception as e:
            logger.info("style learn: external corpus unavailable: %s", e)

    rules = await distill_style_rules(llm, exemplars, max_rules=max_rules)
    if not rules:
        return {"added": 0, "rules": [], "sources": {"vault": len(vault_notes), "fandom": n_fandom, "wikipedia": n_wiki}}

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

    return {
        "added": added,
        "rules": rules,
        "sources": {"vault": len(vault_notes), "fandom": n_fandom, "wikipedia": n_wiki},
    }

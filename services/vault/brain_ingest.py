"""
services/vault/brain_ingest.py

Vault → Brain: an LLM reads the Obsidian vault and distils durable, in-universe
facts from each player-facing article into the Brain (long-term memory). This is
a *curated cache* atop the live WikiMap/ChromaDB study the Lorekeeper already
does; its payoff is persistent, structured lore the rest of the app can recall —
notably Atelier's character bible later on.

Diegetic + spoiler-scoped: only player-facing notes are read by default (DM-only
``0. DM Centre`` / ``0. Prep`` are excluded unless ``include_dm``), and facts are
stored as in-world statements, never out-of-universe framing.
"""

from __future__ import annotations

import logging
from typing import Awaitable, Callable, Dict, List, Optional

from services.lorekeeper.jsonparse import parse_json_array

logger = logging.getLogger(__name__)

LLM = Callable[[List[Dict[str, str]]], Awaitable[str]]

_MAX_BODY = 3000          # chars of article body fed to the model
_MAX_FACTS_PER_NOTE = 5
_CATEGORY = "lore"

_EXTRACT_SYSTEM = (
    "You are a loremaster cataloguing a fantasy campaign wiki into a knowledge "
    "base. From one article you extract only ENDURING, in-world facts: what a "
    "person/place/faction/thing IS, its key relationships, allegiances, titles, "
    "and locations. Write each as ONE concise in-universe statement in the past "
    "tense. Never reference the game, sessions, players, episodes, dice, or any "
    "out-of-world framing. Skip transient events, trivia, and speculation."
)

_EXTRACT_USER = """Article: "{title}"
{body}

Return ONLY a JSON array (no prose, no code fences) of at most {maxf} objects:
  {{"text": "one durable in-world fact, under 20 words", "category": "lore"}}
If the article states no enduring facts, return []."""


async def extract_note_facts(title: str, body: str, llm: LLM, max_facts: int = _MAX_FACTS_PER_NOTE) -> List[Dict[str, str]]:
    """Extract up to ``max_facts`` durable in-world facts from one note.

    Returns ``[]`` (never raises) on an empty note or an unparseable reply, so a
    bad note never aborts a whole ingest run.
    """
    text = (body or "").strip()
    if not text:
        return []
    user = _EXTRACT_USER.format(title=title or "Untitled", body=text[:_MAX_BODY], maxf=max_facts)
    messages = [{"role": "system", "content": _EXTRACT_SYSTEM}, {"role": "user", "content": user}]
    try:
        reply = await llm(messages)
    except Exception as e:
        logger.info("brain ingest: extraction failed for %r: %s", title, e)
        return []

    facts: List[Dict[str, str]] = []
    seen = set()
    for raw in parse_json_array(reply):
        if isinstance(raw, str):
            fact_text = raw.strip()
        elif isinstance(raw, dict):
            fact_text = str(raw.get("text") or "").strip()
        else:
            continue
        if len(fact_text) < 5:
            continue
        key = fact_text.lower()
        if key in seen:
            continue
        seen.add(key)
        facts.append({"text": fact_text, "category": _CATEGORY})
        if len(facts) >= max_facts:
            break
    return facts


def _is_text_duplicate(new_text: str, existing: List[Dict], threshold: float = 0.6) -> bool:
    """Jaccard-similarity dedup against existing memory texts (shared with the
    chat memory extractor's approach)."""
    new_tokens = set(new_text.lower().split())
    if not new_tokens:
        return False
    for entry in existing:
        old = set((entry.get("text", "") or "").lower().split())
        if not old:
            continue
        if len(new_tokens & old) / len(new_tokens | old) >= threshold:
            return True
    return False


async def ingest_vault_to_brain(
    vault_root: str,
    llm: LLM,
    memory_manager,
    memory_vector=None,
    owner: Optional[str] = None,
    include_dm: bool = False,
    max_notes: int = 60,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[str, int]:
    """Read the vault and add new durable lore facts to the Brain.

    Player-facing only by default. Deduplicates against the owner's existing
    memories (exact + fuzzy) before adding, stamps each with ``source="vault"``
    and the originating note path. Returns ``{scanned, candidates, added}``.
    """
    from services.vault.scanner import scan_vault

    notes = [n for n in scan_vault(vault_root) if (include_dm or not n.is_dm) and (n.body or "").strip()]
    # Substantial articles first; cap so a huge vault doesn't run unbounded.
    notes.sort(key=lambda n: len(n.body or ""), reverse=True)
    notes = notes[:max_notes]

    existing = memory_manager.load_all()
    mine = [e for e in existing if (e.get("owner") == owner or e.get("owner") is None)] if owner else existing
    seen = {(e.get("text", "") or "").strip().lower() for e in mine}

    added = 0
    candidates = 0
    for i, note in enumerate(notes, 1):
        if progress:
            try:
                progress(i, len(notes), note.title)
            except Exception:
                pass
        for fact in await extract_note_facts(note.title, note.body, llm):
            text = fact["text"]
            candidates += 1
            low = text.lower()
            if low in seen:
                continue
            if memory_manager.find_duplicates(text, mine):
                continue
            if _is_text_duplicate(text, mine):
                continue
            entry = memory_manager.add_entry(text, source="vault", category=fact["category"], owner=owner)
            entry["source_note"] = note.rel_path   # provenance (kept by save())
            mine.append(entry)
            existing.append(entry)
            seen.add(low)
            if memory_vector is not None and getattr(memory_vector, "healthy", False):
                try:
                    memory_vector.add(entry["id"], text)
                except Exception as e:
                    logger.info("brain ingest: vector add failed for %s: %s", entry["id"], e)
            added += 1

    if added:
        memory_manager.save(existing)
        try:
            from src.event_bus import fire_event
            for _ in range(added):
                fire_event("memory_added", owner)
        except Exception:
            logger.debug("brain ingest: memory_added event dispatch failed", exc_info=True)
        logger.info("Vault→Brain: added %d lore facts from %d notes", added, len(notes))

    return {"scanned": len(notes), "candidates": candidates, "added": added}

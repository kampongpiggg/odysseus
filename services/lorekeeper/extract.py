"""
services/lorekeeper/extract.py

Stage 1 of the Lorekeeper pipeline: read a cleaned session recap and pull out the
*entities* worth a wiki article — the NPCs, places, factions, and notable items or
events the party encountered — each with the concrete facts the recap reveals.

The LLM does the reading; this module just frames the prompt and parses the reply
into ``ExtractedEntity`` records. The model is injected as an async
``llm(messages) -> str`` so the stage is endpoint-agnostic and stub-testable.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional

from services.lorekeeper.jsonparse import parse_json_array

logger = logging.getLogger(__name__)

LLM = Callable[[List[Dict[str, str]]], Awaitable[str]]

# Type vocabulary = the vault's actual ``2. The World`` subfolders, so extracted
# types line up 1:1 with where articles live (and with the infobox templates).
# The planner still reconciles a coined type against folders that exist.
ENTITY_TYPES = (
    "People",
    "Locations",
    "Nations",
    "Organisations",
    "History",
    "Others",
)


@dataclass
class ExtractedEntity:
    """One article-worthy thing the recap talks about."""

    name: str
    entity_type: str = ""           # one of ENTITY_TYPES (a hint; planner may remap)
    aliases: List[str] = field(default_factory=list)
    # Concise, factual prose of what *this recap* establishes about the entity —
    # the raw material the generator turns into an article section.
    summary: str = ""


_SYSTEM = (
    "You are a meticulous lore archivist for a Dungeons & Dragons campaign wiki. "
    "You read a session recap and identify the entities that deserve a wiki "
    "article: named people (NPCs), locations, nations, organisations, notable "
    "items, creatures, and significant events. You never invent facts — you only "
    "record what the recap states or clearly implies."
)

_INSTRUCTIONS = """\
From the session recap below, extract the article-worthy entities.

Return ONLY a JSON array (no prose, no code fences). Each element is an object:
  {{
    "name": "the entity's canonical name",
    "type": "one of: {types}",
    "aliases": ["other names or titles used for it", ...],
    "summary": "2-5 sentences of concrete facts about it, stated as in-world history"
  }}

Type guidance:
- People = named individuals (NPCs). Locations = settlements/places. Nations =
  countries/realms. Organisations = factions/guilds/councils.
- History = battles, wars, treaties, and other significant events.
- Others = creatures/monsters, items, and anything that fits none of the above.

Rules:
- Skip the player characters themselves and purely generic things ("a guard").
- Prefer the canonical name as the title; put nicknames/titles in aliases.
- "summary" must be grounded in the recap only. Do not speculate or add lore.
- Write "summary" in-universe: state facts as established history. Never reference
  the session, the recap, the players, or any out-of-world framing.
- If nothing is article-worthy, return [].
{known}
=== SESSION RECAP ===
{recap}
"""

_KNOWN_BLOCK = """
These articles already exist in the wiki. If the recap refers to any of them,
use the EXACT name below as "name" so it maps to the existing article:
{names}
"""


def _coerce_entity(raw: object) -> ExtractedEntity | None:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()
    if not name:
        return None
    aliases_raw = raw.get("aliases") or []
    if isinstance(aliases_raw, str):
        aliases = [a.strip() for a in aliases_raw.split(",") if a.strip()]
    elif isinstance(aliases_raw, list):
        aliases = [str(a).strip() for a in aliases_raw if str(a).strip()]
    else:
        aliases = []
    # Drop an alias that merely repeats the name (case-insensitive).
    aliases = [a for a in aliases if a.lower() != name.lower()]
    return ExtractedEntity(
        name=name,
        entity_type=str(raw.get("type") or raw.get("entity_type") or "").strip(),
        aliases=aliases,
        summary=str(raw.get("summary") or "").strip(),
    )


async def extract_entities(
    recap_md: str, llm: LLM, known_names: Optional[List[str]] = None
) -> List[ExtractedEntity]:
    """Extract article-worthy entities from a cleaned recap.

    ``known_names`` is an optional list of existing article names/aliases; passing
    it nudges the model to canonicalize entities to names the vault already uses,
    improving append-vs-new resolution and linking.

    Returns ``[]`` (never raises) when the recap is empty or the model reply
    can't be parsed, so the pipeline degrades to "nothing to draft".
    """
    if not recap_md or not recap_md.strip():
        return []

    known_block = ""
    if known_names:
        # Cap so a large vault doesn't blow the context window of a small model.
        capped = [n for n in known_names if n][:80]
        if capped:
            known_block = _KNOWN_BLOCK.format(names="\n".join(f"- {n}" for n in capped))

    prompt = _INSTRUCTIONS.format(
        types=", ".join(ENTITY_TYPES), recap=recap_md.strip(), known=known_block
    )
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": prompt},
    ]
    reply = await llm(messages)

    entities: List[ExtractedEntity] = []
    seen: set[str] = set()
    for raw in parse_json_array(reply):
        ent = _coerce_entity(raw)
        if ent is None:
            continue
        key = ent.name.lower()
        if key in seen:  # de-dup repeated names, keep the first (richest) mention
            continue
        seen.add(key)
        entities.append(ent)

    logger.info("Lorekeeper extract: %d entities from recap", len(entities))
    return entities

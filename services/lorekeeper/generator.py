"""
services/lorekeeper/generator.py

Stage 3 of the Lorekeeper pipeline: turn an :class:`EditPlan` into a draft. For a
*new* entity it writes a short Wikipedia-style article; for an *existing* one it
writes just the new section the session adds. The model is injected as an async
``llm(messages) -> str``.

New articles also get the vault's per-type ``> [!infobox]`` skeleton (see
``templates.py``) so drafts match the wiki's house layout.

The model emits bare ``[[Name]]`` links; :func:`rewrite_wikilinks` rewrites the
ones that resolve to a real note into the vault's relative-path-with-alias house
style, computed for the article's *destination* folder (not ``_inbox/``) so the
links survive being filed/merged. Unresolved ``[[Name]]`` links are left intact —
Obsidian still resolves them by title once the article lands.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Awaitable, Callable, Dict, List, Optional

from services.lorekeeper.planner import EditPlan
from services.lorekeeper.templates import infobox_for
from services.vault.paths import INBOX_DIRNAME
from services.vault.writer import format_wikilink

logger = logging.getLogger(__name__)

LLM = Callable[[List[Dict[str, str]]], Awaitable[str]]

# Internal links [[...]] but NOT embeds ![[...]].
_LINK_RE = re.compile(r"(?<!!)\[\[([^\]]+?)\]\]")


@dataclass
class GeneratedDraft:
    """A draft ready to hand to ``write_draft``."""

    title: str
    filename: str
    body: str
    frontmatter: Dict[str, object] = field(default_factory=dict)
    mode: str = "new"
    entity_type: str = ""
    target_path: Optional[str] = None     # the article an append extends
    dest_hint: str = ""                   # intended folder for a new article


_SYSTEM = (
    "You are a lore archivist writing player-facing articles for a Dungeons & "
    "Dragons campaign wiki, in a neutral, encyclopedic (Wikipedia-like) voice, "
    "written in the past tense. You write only what the provided facts support — "
    "you never invent events, names, or relationships, and you never reveal "
    "DM-only secrets or out-of-character information; include only what the "
    "players would know in-world. You match the house style of the example "
    "articles.\n\n"
    "Write strictly in-universe (diegetic): treat every event as established "
    "historical fact within the world. NEVER reference the game or its framing — "
    "no mention of sessions, recaps, campaigns, players, the party as 'players', "
    "the DM, dice, or anything real-world or out-of-character. Forbidden phrasings "
    "include 'in this session', 'this session', 'the recap', 'the players learned', "
    "'it was noted', and any similar meta-narration. Describe what happened in the "
    "world, not how the information was obtained."
)

# First level-2 heading in a body (used to record an append's target_section).
_FIRST_H2 = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


def _first_heading(body: str) -> str:
    m = _FIRST_H2.search(body or "")
    return m.group(1).strip() if m else ""

_LINK_RULES = """\
When you mention another entity that appears in this ALLOWED LINK LIST, wrap it in \
Obsidian wikilink brackets, e.g. [[{example}]]. Only link names from this list; \
never invent links. Do not link the article's own subject.

ALLOWED LINK LIST:
{links}
"""

_NEW_TMPL = """\
Write a wiki article for **{name}** ({etype}).

Use ONLY these facts:
{summary}

{link_rules}
Produce the article in this EXACT order:
1. (Optional) If the recap has a memorable in-world quote about {name}, an epigraph:
   `> [!abstract]+ Quote` then a line `> *"..."* - **Speaker**`. Omit entirely if
   there is no fitting quote — do not invent one.
2. This infobox callout verbatim — keep every `> ` prefix and table pipe, fill ONLY
   the cells the facts support, and leave the rest blank (keep the empty row):
{infobox}
3. A one or two sentence lead paragraph defining what {name} is.
4. `##` sections only where the facts support them.

Do NOT output YAML frontmatter and do NOT repeat the title as an H1 — the filename
is the title. Output Markdown only; this is a seed article to be expanded.

{exemplars}"""

_APPEND_TMPL = """\
The article **{title}** already exists. Write ONLY new material not already
covered — do not restate what the article already covers.

Existing article (for context; do NOT repeat it):
---
{existing}
---

New facts about {title}:
{summary}

{link_rules}
Format:
- Begin with a single `##` heading that names the in-world development, event, or
  period being described (e.g. "The Siege of Ardent", "Later years") — never a
  session number, a date of play, or any meta label.
- Then concise prose under it, in the same in-universe encyclopedic voice. Output
  Markdown only — just the new section.
- Do NOT output YAML frontmatter or restate existing content."""


def _exemplars_block(exemplars: List[str]) -> str:
    if not exemplars:
        return ""
    blocks = "\n\n".join(f"--- EXAMPLE ARTICLE ---\n{ex}" for ex in exemplars)
    return f"Match the style of these existing articles:\n{blocks}\n"


def _style_refs_block(style_refs: Optional[List[Dict[str, str]]]) -> str:
    """Reference excerpts from the external style sources (Critical Role wiki +
    Wikipedia). The model studies their *encyclopedic register and structure*
    only — never their content, and never their framing.

    Important: the Critical Role episode articles are written as out-of-universe
    *recaps* (episode numbers, cast/player names, "in this episode"). We want the
    opposite voice — strictly in-universe — so the instruction is explicit that
    only the encyclopedic register transfers, not the recap framing."""
    if not style_refs:
        return ""
    blocks = "\n\n".join(
        f"--- STYLE REFERENCE ({r.get('source', 'reference')}) ---\n{r.get('text', '')}"
        for r in style_refs if r.get("text")
    )
    if not blocks:
        return ""
    return (
        "\nStudy these reference articles for ENCYCLOPEDIC REGISTER AND STRUCTURE "
        "ONLY — sentence rhythm, neutrality, how facts are organised. Do NOT copy "
        "their content, subjects, or wording. CRITICALLY: some are out-of-universe "
        "episode recaps (they name players/cast, episode numbers, 'this episode'). "
        "Do NOT imitate that framing — your article stays strictly in-universe, as "
        "in-world history, with no mention of episodes, sessions, players, or cast:\n"
        + blocks + "\n"
    )


def _style_rules_block(style_rules: Optional[List[str]]) -> str:
    """The house writing style as distilled rules from the Brain (learned from the
    vault + Critical Role wiki + Wikipedia). Cheaper and more controllable than
    raw few-shot articles, and the user can edit them."""
    if not style_rules:
        return ""
    lines = "\n".join(f"- {r.strip()}" for r in style_rules if r and r.strip())
    if not lines:
        return ""
    return (
        "\nFollow this house writing style (learned from the vault, the Critical "
        "Role wiki, and Wikipedia). Apply the register and structure; stay strictly "
        "in-universe:\n" + lines + "\n"
    )


def _link_rules_block(plan: EditPlan) -> str:
    targets = plan.link_targets
    if not targets:
        return ""
    return _LINK_RULES.format(example=targets[0], links="\n".join(f"- {t}" for t in targets))


def _safe_stem(name: str) -> str:
    # The writer sanitises too; we just trim brackets that would confuse links.
    return (name or "").replace("[", "").replace("]", "").strip()


def rewrite_wikilinks(body: str, wikimap, from_rel: str) -> str:
    """Rewrite bare ``[[Name]]`` links that resolve to a real note into
    relative-path-with-alias style for a draft at ``from_rel``.

    Links already written as paths (containing ``/``), embeds, or links to an
    unresolved name are left untouched.
    """
    def _sub(m: re.Match) -> str:
        inner = m.group(1)
        raw = inner
        alias = ""
        if "|" in inner:
            inner, alias = inner.split("|", 1)
        # Leave heading-anchored or path-style links as the model wrote them.
        if "/" in inner or "#" in inner:
            return m.group(0)
        target = inner.strip()
        resolved = wikimap.resolve_name(target) if target else None
        if not resolved:
            return m.group(0)
        return format_wikilink(resolved, alias.strip() or target, from_rel=from_rel)

    return _LINK_RE.sub(_sub, body or "")


def _build_frontmatter(plan: EditPlan, session_label: str, body: str) -> Dict[str, object]:
    """Provenance frontmatter in the shape the design spec calls for: a top-level
    ``lorekeeper`` flag, the generation date, and the draft's target (an existing
    article name + section for appends, or ``NEW``)."""
    fm: Dict[str, object] = {"lorekeeper": True, "generated": date.today().isoformat()}
    if session_label:
        fm["session"] = session_label

    if plan.mode == "append":
        fm["target"] = plan.existing_title or plan.entity.name
        section = _first_heading(body)
        if section:
            fm["target_section"] = section
        if plan.target_path:
            fm["appends_to"] = plan.target_path
    else:
        fm["target"] = "NEW"
        if plan.entity_type:
            fm["entity_type"] = plan.entity_type
        if plan.dest_hint:
            fm["suggested_path"] = plan.dest_hint
        if plan.entity.aliases:
            fm["aliases"] = list(plan.entity.aliases)

    fm["tags"] = ["lorekeeper/draft"]
    return fm


async def generate_draft(
    plan: EditPlan,
    llm: LLM,
    session_label: str = "",
    style_refs: Optional[List[Dict[str, str]]] = None,
    style_rules: Optional[List[str]] = None,
) -> GeneratedDraft:
    """Generate the draft body + frontmatter for one :class:`EditPlan`.

    Style guidance for a NEW article, in priority order:
    - ``style_rules`` — the user's distilled house-style rules from the Brain
      (preferred; see :mod:`services.lorekeeper.style_learn`), else
    - ``style_refs`` — raw external exemplars (Critical Role wiki + Wikipedia)
      as a fallback when no style has been learned into the Brain yet.
    """
    entity = plan.entity
    link_rules = _link_rules_block(plan)

    if plan.mode == "append":
        title = plan.existing_title or entity.name
        user = _APPEND_TMPL.format(
            title=title,
            existing=(plan.existing_body or "")[:4000],
            summary=entity.summary or "(no additional detail provided)",
            link_rules=link_rules,
        )
        # One stable accretion file per entity (no session suffix) so every
        # later paste appends into the same file instead of spawning duplicates.
        stem = _safe_stem(title)
        filename = f"{stem} — additions"
    else:
        title = entity.name
        user = _NEW_TMPL.format(
            name=entity.name,
            etype=plan.entity_type or "entity",
            summary=entity.summary or "(only the name is known so far)",
            link_rules=link_rules,
            infobox=infobox_for(plan.entity_type or "Others"),
            # Prefer the Brain's distilled style rules; fall back to raw external
            # exemplars only when none have been learned yet.
            exemplars=_exemplars_block(plan.exemplars) + (
                _style_rules_block(style_rules) if style_rules else _style_refs_block(style_refs)
            ),
        )
        filename = _safe_stem(entity.name)

    messages = [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user}]
    body = (await llm(messages)).strip()

    return GeneratedDraft(
        title=title,
        filename=filename or "Untitled Draft",
        body=body,
        frontmatter=_build_frontmatter(plan, session_label, body),
        mode=plan.mode,
        entity_type=plan.entity_type,
        target_path=plan.target_path,
        dest_hint=plan.dest_hint,
    )


def _destination_rel(draft: GeneratedDraft) -> str:
    """Where the draft's content will actually *live* — what its relative links
    must be computed against so they survive the move out of ``_inbox/``.

    Append content is pasted into the existing article, so links are relative to
    that article's folder; a new article is relative to its intended type folder
    (``dest_hint``). Falls back to ``_inbox/`` only when there's no known home.
    """
    if draft.mode == "append" and draft.target_path:
        return draft.target_path
    if draft.dest_hint:
        return f"{draft.dest_hint}/{draft.filename}.md"
    return f"{INBOX_DIRNAME}/{draft.filename}.md"


def finalize_body(draft: GeneratedDraft, wikimap) -> str:
    """Rewrite the draft's wikilinks relative to where the content will end up
    (the existing article for appends, the type folder for new articles), so they
    don't break when the draft is filed out of ``_inbox/``."""
    return rewrite_wikilinks(draft.body, wikimap, _destination_rel(draft))

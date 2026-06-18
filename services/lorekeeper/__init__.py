"""
services/lorekeeper/ — recap → wiki-article drafts (D&D refactor, Phase 1).

Pastes a Homebrewery session recap, studies the Obsidian vault, and writes
Wikipedia-style draft articles into ``<vault>/_inbox/``. See
``docs/design-dnd-refactor.md``.

Pipeline: ``clean_recap`` → ``extract_entities`` → ``plan_edits`` →
``generate_draft`` → ``write_draft``, orchestrated by ``LorekeeperService``.
"""

from services.lorekeeper.cleaner import clean_recap
from services.lorekeeper.extract import ExtractedEntity, extract_entities
from services.lorekeeper.generator import GeneratedDraft, generate_draft
from services.lorekeeper.planner import EditPlan, plan_edits
from services.lorekeeper.service import LorekeeperService, RunResult, make_llm

__all__ = [
    "clean_recap",
    "extract_entities",
    "ExtractedEntity",
    "plan_edits",
    "EditPlan",
    "generate_draft",
    "GeneratedDraft",
    "LorekeeperService",
    "RunResult",
    "make_llm",
]

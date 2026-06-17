"""
services/lorekeeper/ — recap → wiki-article drafts (D&D refactor, Phase 1).

Pastes a Homebrewery session recap, studies the Obsidian vault, and writes
Wikipedia-style draft articles into ``<vault>/_inbox/``. See
``docs/design-dnd-refactor.md``.

Currently implemented (Phase 1a, partial): the Homebrewery ``cleaner``. The
extraction → planning → generation pipeline and routes are not built yet.
"""

from services.lorekeeper.cleaner import clean_recap

__all__ = ["clean_recap"]

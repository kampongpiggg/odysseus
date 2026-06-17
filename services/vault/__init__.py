"""
services/vault/ — Obsidian vault foundation for the D&D refactor.

A read-only layer that scans the campaign vault, builds a wiki map, and stages
Lorekeeper drafts into ``<vault>/_inbox/`` (the only writable location). See
``docs/design-dnd-refactor.md`` for the full design.
"""

from services.vault.paths import (
    DM_DIRS,
    IGNORED_DIRS,
    INBOX_DIRNAME,
    get_inbox_dir,
    get_vault_path,
    is_within_vault,
    validate_vault_path,
)
from services.vault.scanner import Note, WikiLink, parse_note, scan_vault
from services.vault.wikimap import WikiMap
from services.vault.writer import format_embed, format_wikilink, write_draft

__all__ = [
    "DM_DIRS",
    "IGNORED_DIRS",
    "INBOX_DIRNAME",
    "get_inbox_dir",
    "get_vault_path",
    "is_within_vault",
    "validate_vault_path",
    "Note",
    "WikiLink",
    "parse_note",
    "scan_vault",
    "WikiMap",
    "format_embed",
    "format_wikilink",
    "write_draft",
]

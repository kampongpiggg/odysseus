"""
services/vault/paths.py

Vault location, validation, and path-safety helpers.

The Obsidian vault is treated as **read-only**: the scanner/index only ever read
it. The single writable location is ``<vault>/_inbox/`` (see ``writer.py``) — and
even there we only ever *create new* files, never modify or delete existing ones.
"""

from __future__ import annotations

import os
from typing import Tuple

# The only writable directory inside the vault — Lorekeeper draft staging.
INBOX_DIRNAME = "_inbox"

# Directories never scanned or indexed. ``_inbox`` is our own draft staging;
# ``z_Templates`` holds Obsidian callout snippets, not articles.
IGNORED_DIRS = {".obsidian", ".trash", INBOX_DIRNAME, "z_Templates"}

# Folders whose notes are DM-only: they may be read for context but must never
# be surfaced into player-facing drafts. Marked ``is_dm`` by the scanner.
DM_DIRS = {"0. DM Centre", "0. Prep"}


def get_vault_path() -> str:
    """Return the configured vault root, or ``''`` if unset."""
    from src.settings import get_setting

    return (get_setting("vault_path", "") or "").strip()


def validate_vault_path(path: str) -> Tuple[bool, str]:
    """Return ``(ok, reason)``.

    A valid vault exists, is a directory, and contains a ``.obsidian/`` folder —
    the cheap, reliable signal that this is an Obsidian vault and not an arbitrary
    directory a user pointed us at by mistake.
    """
    if not path or not path.strip():
        return False, "No vault path configured."
    p = path.strip()
    if not os.path.exists(p):
        return False, f"Path does not exist: {p}"
    if not os.path.isdir(p):
        return False, f"Path is not a directory: {p}"
    if not os.path.isdir(os.path.join(p, ".obsidian")):
        return False, "Not an Obsidian vault (no .obsidian/ folder)."
    return True, ""


def get_inbox_dir(vault_root: str) -> str:
    """Absolute path to the vault's draft inbox (not created here)."""
    return os.path.join(vault_root, INBOX_DIRNAME)


def is_within_vault(vault_root: str, target: str) -> bool:
    """True iff *target* resolves to a path inside (or equal to) *vault_root*.

    Path-traversal guard: resolves symlinks and ``..`` via ``realpath`` before
    comparing, so ``<vault>/_inbox/../../etc/passwd`` is rejected. Works for
    targets that do not exist yet (a draft we are about to write).
    """
    try:
        root = os.path.realpath(vault_root)
        tgt = os.path.realpath(target)
    except (OSError, ValueError):
        return False
    try:
        return os.path.commonpath([root, tgt]) == root
    except ValueError:
        # Raised when the paths live on different drives (Windows) or mix
        # absolute/relative — either way, not inside the vault.
        return False

"""
services/vault/wikimap.py

The wiki map: a folder-path-resolved graph of the vault built from scanned notes.
It answers two questions the Lorekeeper planner needs:

  - given a name/alias, which note is it?            -> resolve_name
  - given a link as written in a note, where does it point?  -> resolve_link

Obsidian links in this vault are relative-path-with-alias
(``[[../2. The World/People/X|X]]``), but Obsidian also resolves bare-title links
(``[[X]]``), so resolution tries a path interpretation first, then title/alias.
"""

from __future__ import annotations

import os
from typing import Dict, List, Optional

from services.vault.scanner import Note, parse_note, scan_vault


def _norm(name: str) -> str:
    return name.strip().lower()


def _strip_md(path: str) -> str:
    return path[:-3] if path.lower().endswith(".md") else path


def _note_name(rel_path: str) -> str:
    """Obsidian note name = filename stem (this is what bare links resolve to)."""
    return _strip_md(os.path.basename(rel_path))


class WikiMap:
    """In-memory index of vault notes keyed by path, title, and alias."""

    def __init__(self) -> None:
        self.by_path: Dict[str, Note] = {}
        self.by_name: Dict[str, List[str]] = {}    # norm filename stem -> [rel_path,...]
        self.by_title: Dict[str, List[str]] = {}   # norm display title -> [rel_path,...]
        self.by_alias: Dict[str, List[str]] = {}   # norm alias -> [rel_path,...]

    # ------------------------------------------------------------------
    # Construction / maintenance
    # ------------------------------------------------------------------

    @classmethod
    def build(cls, vault_root: str) -> "WikiMap":
        wm = cls()
        for note in scan_vault(vault_root):
            wm.add(note)
        return wm

    def add(self, note: Note) -> None:
        """Add or replace a note in the map."""
        if note.rel_path in self.by_path:
            self.remove(note.rel_path)
        self.by_path[note.rel_path] = note
        self.by_name.setdefault(_norm(_note_name(note.rel_path)), []).append(note.rel_path)
        self.by_title.setdefault(_norm(note.title), []).append(note.rel_path)
        for alias in note.aliases:
            self.by_alias.setdefault(_norm(alias), []).append(note.rel_path)

    def remove(self, rel_path: str) -> None:
        note = self.by_path.pop(rel_path, None)
        if note is None:
            return
        self._discard(self.by_name, _norm(_note_name(rel_path)), rel_path)
        self._discard(self.by_title, _norm(note.title), rel_path)
        for alias in note.aliases:
            self._discard(self.by_alias, _norm(alias), rel_path)

    @staticmethod
    def _discard(index: Dict[str, List[str]], key: str, rel_path: str) -> None:
        paths = index.get(key)
        if not paths:
            return
        index[key] = [p for p in paths if p != rel_path]
        if not index[key]:
            del index[key]

    def update(self, vault_root: str, changed_paths: Optional[List[str]] = None) -> None:
        """Incrementally refresh the map.

        With ``changed_paths`` (absolute or vault-relative), re-parse just those
        notes (and drop any that no longer exist). Without it, rebuild from the
        notes whose on-disk mtime differs from what we hold.
        """
        if changed_paths is None:
            changed_paths = [
                note.abs_path
                for note in list(self.by_path.values())
                if self._mtime(note.abs_path) != note.mtime
            ]
            # Also pick up brand-new notes.
            known = {n.abs_path for n in self.by_path.values()}
            for note in scan_vault(vault_root):
                if note.abs_path not in known:
                    self.add(note)

        for path in changed_paths:
            abs_path = path if os.path.isabs(path) else os.path.join(vault_root, path)
            rel = os.path.relpath(abs_path, vault_root).replace(os.sep, "/")
            if os.path.exists(abs_path):
                self.add(parse_note(abs_path, vault_root))
            else:
                self.remove(rel)

    @staticmethod
    def _mtime(abs_path: str) -> float:
        try:
            return os.path.getmtime(abs_path)
        except OSError:
            return -1.0

    # ------------------------------------------------------------------
    # Resolution
    # ------------------------------------------------------------------

    def resolve_name(self, name: str) -> Optional[str]:
        """Resolve a bare name to a note rel_path.

        Order mirrors Obsidian: filename (note name) first, then alias, then the
        display title as a last resort. On a collision, returns the first match
        (callers needing disambiguation should use the path-aware ``resolve_link``).
        """
        key = _norm(name)
        for index in (self.by_name, self.by_alias, self.by_title):
            if key in index:
                return index[key][0]
        return None

    def resolve_link(self, raw_target: str, from_path: str) -> Optional[str]:
        """Resolve a link *as written in* ``from_path`` to a note rel_path.

        Tries a path interpretation first (relative to the linking note, or from
        the vault root), then falls back to bare title/alias resolution.
        """
        target = (raw_target or "").strip()
        if not target:
            return None

        looks_like_path = "/" in target or target.startswith(".")
        if looks_like_path:
            from_dir = os.path.dirname(from_path)
            for base in (from_dir, ""):  # relative to the note, then vault root
                joined = os.path.normpath(os.path.join(base, target)).replace(os.sep, "/")
                candidate = joined if joined.lower().endswith(".md") else joined + ".md"
                if candidate in self.by_path:
                    return candidate

        # Title / alias (Obsidian resolves bare-title links regardless of folder).
        leaf = _strip_md(os.path.basename(target))
        return self.resolve_name(leaf)

    def resolved_links(self, note: Note) -> List[tuple]:
        """Return ``[(WikiLink, resolved_rel_path_or_None), ...]`` for a note."""
        return [
            (link, self.resolve_link(link.target, note.rel_path))
            for link in note.links
        ]

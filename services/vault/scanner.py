"""
services/vault/scanner.py

Read-only Obsidian vault scanner. Walks the vault, parses each markdown note's
frontmatter, headings, and Obsidian wikilinks/embeds, and classifies it by entity
type (subfolder) and DM-visibility. Pure filesystem reads — no writes, no network.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Tuple

import yaml

from services.vault.paths import DM_DIRS, IGNORED_DIRS

# Leading YAML frontmatter block: --- ... --- at the very top of the file.
_FRONTMATTER_RE = re.compile(r"^﻿?---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
# ATX headings at line start (so `> # Title` inside a callout is NOT a heading).
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$", re.MULTILINE)
# Obsidian embeds ![[...]] and internal links [[...]] (links exclude embeds).
_EMBED_RE = re.compile(r"!\[\[([^\]]+?)\]\]")
_LINK_RE = re.compile(r"(?<!!)\[\[([^\]]+?)\]\]")


@dataclass
class WikiLink:
    """A parsed ``[[target#heading|alias]]`` or ``![[embed]]`` reference."""

    target: str          # path or title, exactly as written (no #heading/|alias)
    heading: str = ""    # text after '#', if any
    alias: str = ""      # display text after '|', if any
    is_embed: bool = False
    raw: str = ""        # full inner text between the brackets


@dataclass
class Note:
    """A single parsed vault note."""

    rel_path: str                       # posix-style, relative to vault root
    abs_path: str
    title: str
    aliases: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    headings: List[str] = field(default_factory=list)
    area: str = ""                      # top-level folder (e.g. "2. The World")
    entity_type: str = ""               # immediate parent folder (e.g. "People")
    is_dm: bool = False
    frontmatter: Dict[str, Any] = field(default_factory=dict)
    body: str = ""
    links: List[WikiLink] = field(default_factory=list)
    embeds: List[WikiLink] = field(default_factory=list)
    mtime: float = 0.0


def _posix(path: str) -> str:
    return path.replace(os.sep, "/")


def iter_note_paths(vault_root: str) -> Iterator[str]:
    """Yield absolute paths of every ``.md`` note, skipping ignored directories."""
    for dirpath, dirnames, filenames in os.walk(vault_root):
        # Prune ignored dirs in-place so os.walk never descends into them.
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        for fname in filenames:
            if fname.lower().endswith(".md"):
                yield os.path.join(dirpath, fname)


def _as_list(value: Any) -> List[str]:
    """Normalize a frontmatter scalar/list/comma-string into a list of strings."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        if "," in value:
            return [s.strip() for s in value.split(",") if s.strip()]
        return [value.strip()] if value.strip() else []
    return [str(value).strip()]


def parse_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    """Split a leading YAML frontmatter block from the body.

    Returns ``(frontmatter_dict, body)``. Malformed or non-mapping frontmatter
    yields ``({}, original_text)`` rather than raising.
    """
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}, text
    if not isinstance(data, dict):
        return {}, text
    return data, text[m.end():]


def _parse_link_inner(inner: str, is_embed: bool) -> WikiLink:
    raw = inner
    alias = ""
    if "|" in inner:
        inner, alias = inner.split("|", 1)
    heading = ""
    if "#" in inner:
        inner, heading = inner.split("#", 1)
    return WikiLink(
        target=inner.strip(),
        heading=heading.strip(),
        alias=alias.strip(),
        is_embed=is_embed,
        raw=raw.strip(),
    )


def _extract_links(body: str) -> Tuple[List[WikiLink], List[WikiLink]]:
    embeds = [_parse_link_inner(m.group(1), True) for m in _EMBED_RE.finditer(body)]
    links = [_parse_link_inner(m.group(1), False) for m in _LINK_RE.finditer(body)]
    return links, embeds


def _classify(rel_path: str) -> Tuple[str, str, bool]:
    """Return ``(area, entity_type, is_dm)`` derived from the note's location."""
    parts = _posix(rel_path).split("/")
    area = parts[0] if parts else ""
    # entity_type = immediate parent folder (e.g. "2. The World/People/X.md" -> "People").
    entity_type = parts[-2] if len(parts) >= 2 else ""
    is_dm = any(part in DM_DIRS for part in parts)
    return area, entity_type, is_dm


def parse_note(abs_path: str, vault_root: str) -> Note:
    """Parse a single note file into a :class:`Note` (read-only)."""
    rel_path = _posix(os.path.relpath(abs_path, vault_root))
    with open(abs_path, "r", encoding="utf-8-sig") as f:
        text = f.read()

    frontmatter, body = parse_frontmatter(text)
    heading_matches = _HEADING_RE.findall(body)
    headings = [h.strip() for _level, h in heading_matches]
    first_h1 = next((h.strip() for level, h in heading_matches if len(level) == 1), "")

    fm_title = frontmatter.get("title")
    title = (
        str(fm_title).strip()
        if isinstance(fm_title, (str, int, float)) and str(fm_title).strip()
        else first_h1
        or os.path.splitext(os.path.basename(abs_path))[0]
    )

    aliases = _as_list(frontmatter.get("aliases")) or _as_list(frontmatter.get("alias"))
    tags = _as_list(frontmatter.get("tags")) or _as_list(frontmatter.get("tag"))
    links, embeds = _extract_links(body)
    area, entity_type, is_dm = _classify(rel_path)

    try:
        mtime = os.path.getmtime(abs_path)
    except OSError:
        mtime = 0.0

    return Note(
        rel_path=rel_path,
        abs_path=abs_path,
        title=title,
        aliases=aliases,
        tags=tags,
        headings=headings,
        area=area,
        entity_type=entity_type,
        is_dm=is_dm,
        frontmatter=frontmatter,
        body=body,
        links=links,
        embeds=embeds,
        mtime=mtime,
    )


def scan_vault(vault_root: str) -> List[Note]:
    """Parse every note in the vault. Skips files that fail to read."""
    import logging

    logger = logging.getLogger(__name__)
    notes: List[Note] = []
    for path in iter_note_paths(vault_root):
        try:
            notes.append(parse_note(path, vault_root))
        except (OSError, UnicodeDecodeError) as e:
            logger.warning("vault scan: could not read %s: %s", path, e)
    return notes

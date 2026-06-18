"""
services/vault/writer.py

The vault's *only* writer. It creates draft files in ``<vault>/_inbox/`` and
nothing else. It never modifies, overwrites, or deletes content **outside**
``_inbox/`` — published vault notes are read-only. The one deliberate exception is
:func:`append_to_draft`, which extends a draft *we previously created inside
``_inbox/``* (Lorekeeper's per-entity accretion across sessions); it is guarded to
the inbox and never touches a published note. Drafts are stamped
``dg-publish: false`` so an unreviewed draft can never publish to the live Digital
Garden.

It also emits Obsidian wikilinks/embeds in the vault's house style
(relative-path-with-alias), computed from the draft's location so they resolve in
Obsidian preview while the draft sits in ``_inbox/``.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional

import yaml

from core.atomic_io import atomic_write_text
from services.vault.paths import get_inbox_dir, is_within_vault

# Characters illegal in filenames on Windows (superset of POSIX needs). We keep
# spaces and case because in Obsidian the filename *is* the human-facing title.
_ILLEGAL_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_filename(name: str) -> str:
    """Sanitize a note title into a safe ``.md`` filename, preserving spaces/case."""
    stem = _ILLEGAL_FILENAME.sub("", (name or "").strip())
    stem = stem.strip(" .")  # no leading/trailing dots or spaces
    stem = stem[:180] if len(stem) > 180 else stem
    return stem or "Untitled Draft"


def _relpath_posix(target_rel: str, from_rel: str) -> str:
    """Relative path from the *directory* of ``from_rel`` to ``target_rel`` (posix)."""
    from_dir = os.path.dirname(from_rel)
    rel = os.path.relpath(target_rel, start=from_dir or ".")
    return rel.replace(os.sep, "/")


def format_wikilink(target_rel: str, alias: str = "", from_rel: str = "") -> str:
    """Render an internal link in relative-path-with-alias style.

    ``from_rel`` is the linking note's vault-relative path (e.g. ``_inbox/Foo.md``);
    the ``.md`` extension is dropped from the link target, matching the vault.
    """
    rel = _relpath_posix(target_rel, from_rel) if from_rel else target_rel.replace(os.sep, "/")
    rel = rel[:-3] if rel.lower().endswith(".md") else rel
    return f"[[{rel}|{alias}]]" if alias else f"[[{rel}]]"


def format_embed(attachment_rel: str, from_rel: str = "") -> str:
    """Render an embed ``![[...]]`` with a relative path, keeping the extension."""
    rel = _relpath_posix(attachment_rel, from_rel) if from_rel else attachment_rel.replace(os.sep, "/")
    return f"![[{rel}]]"


def _render_frontmatter(fm: Dict[str, Any]) -> str:
    body = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip("\n")
    return f"---\n{body}\n---\n"


def _unique_target(inbox: str, stem: str) -> str:
    """First non-colliding ``<stem>.md`` (then ``<stem> 1.md``, …) in the inbox."""
    candidate = os.path.join(inbox, f"{stem}.md")
    if not os.path.exists(candidate):
        return candidate
    i = 1
    while True:
        candidate = os.path.join(inbox, f"{stem} {i}.md")
        if not os.path.exists(candidate):
            return candidate
        i += 1


def write_draft(
    vault_root: str,
    filename: str,
    body: str,
    frontmatter: Optional[Dict[str, Any]] = None,
) -> str:
    """Create a new draft in ``<vault>/_inbox/``. Returns its vault-relative path.

    Guarantees: writes only inside ``_inbox/``; never overwrites (collision
    suffixing); forces ``dg-publish: false``. Raises ``ValueError`` if the
    resolved target would escape the inbox.
    """
    inbox = get_inbox_dir(vault_root)
    os.makedirs(inbox, exist_ok=True)  # the only directory we ever create

    stem = _safe_filename(filename)
    target = _unique_target(inbox, stem)

    # Defense in depth: the resolved target must live inside the inbox.
    real_inbox = os.path.realpath(inbox)
    if not is_within_vault(vault_root, target) or os.path.realpath(os.path.dirname(target)) != real_inbox:
        raise ValueError(f"Refusing to write outside the inbox: {target}")

    fm: Dict[str, Any] = dict(frontmatter or {})
    fm["dg-publish"] = False  # forced — never publish an unreviewed draft

    content = _render_frontmatter(fm) + "\n" + body.rstrip("\n") + "\n"
    atomic_write_text(target, content)

    return os.path.relpath(target, vault_root).replace(os.sep, "/")


def _assert_inside_inbox(vault_root: str, abs_path: str) -> None:
    """Raise ``ValueError`` unless ``abs_path`` is a file directly inside ``_inbox/``.

    The single guard that lets :func:`append_to_draft` extend our own drafts while
    keeping published vault notes strictly read-only.
    """
    real_inbox = os.path.realpath(get_inbox_dir(vault_root))
    if not is_within_vault(vault_root, abs_path) or os.path.realpath(os.path.dirname(abs_path)) != real_inbox:
        raise ValueError(f"Refusing to modify a file outside the inbox: {abs_path}")


def append_to_draft(vault_root: str, draft_rel: str, section_md: str) -> str:
    """Append a new ``##`` section to an existing draft **inside ``_inbox/``**.

    Used for Lorekeeper accretion: when a later session mentions an entity that
    already has an inbox draft, its new titled section is appended to that one
    file instead of spawning a duplicate. Returns the draft's vault-relative path.

    Guarded: refuses to touch anything outside ``_inbox/`` and refuses to create a
    file that does not already exist (callers use :func:`write_draft` for that).
    """
    target = os.path.join(vault_root, draft_rel.replace("/", os.sep))
    _assert_inside_inbox(vault_root, target)
    if not os.path.isfile(target):
        raise ValueError(f"Draft to append does not exist: {target}")

    existing = ""
    try:
        with open(target, encoding="utf-8") as fh:
            existing = fh.read()
    except OSError as e:
        raise ValueError(f"Could not read draft {target}: {e}")

    section = section_md.strip("\n")
    content = existing.rstrip("\n") + "\n\n" + section + "\n"
    atomic_write_text(target, content)

    return os.path.relpath(target, vault_root).replace(os.sep, "/")

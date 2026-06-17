"""Vault scanner: frontmatter, title, classification, links (services/vault/scanner.py)."""

import os

from services.vault import scanner


def _write(p, content):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_parse_frontmatter_classification_and_links(tmp_path):
    note = tmp_path / "2. The World" / "People" / "Senator Arianwen Amadeus.md"
    _write(note, """---
title: Senator Arianwen Amadeus
aliases:
  - Arianwen
  - The Senator
tags: [npc, elf]
---

# Senator Arianwen Amadeus
A noble elf who leads the [[../Organisations/The Cervine Senate|Cervine Senate]].
See also [[Vilde Amadeus]] and ![[../../z_Attachments/portrait.jpg]].
""")
    n = scanner.parse_note(str(note), str(tmp_path))

    assert n.title == "Senator Arianwen Amadeus"
    assert "Arianwen" in n.aliases and "The Senator" in n.aliases
    assert "npc" in n.tags
    assert n.area == "2. The World"
    assert n.entity_type == "People"
    assert n.is_dm is False

    targets = [link.target for link in n.links]
    assert "../Organisations/The Cervine Senate" in targets
    assert "Vilde Amadeus" in targets
    # embeds are separate from links
    assert len(n.embeds) == 1
    assert n.embeds[0].target == "../../z_Attachments/portrait.jpg"
    # alias parsed off the piped link
    senate = next(link for link in n.links if link.target.endswith("Cervine Senate"))
    assert senate.alias == "Cervine Senate"


def test_title_falls_back_to_h1_then_filename(tmp_path):
    note = tmp_path / "2. The World" / "Locations" / "Port.md"
    _write(note, "# The Port\n\nbody")
    assert scanner.parse_note(str(note), str(tmp_path)).title == "The Port"

    note2 = tmp_path / "2. The World" / "Locations" / "NoHeading.md"
    _write(note2, "just text, no heading")
    assert scanner.parse_note(str(note2), str(tmp_path)).title == "NoHeading"


def test_dm_flag(tmp_path):
    note = tmp_path / "0. DM Centre" / "Secrets.md"
    _write(note, "the villain is X")
    assert scanner.parse_note(str(note), str(tmp_path)).is_dm is True


def test_callout_title_is_not_a_heading(tmp_path):
    note = tmp_path / "2. The World" / "Locations" / "Callout.md"
    _write(note, "> [!infobox]\n> # Port M'Kaze\n> body\n\n## Real Heading")
    n = scanner.parse_note(str(note), str(tmp_path))
    assert "Real Heading" in n.headings
    assert "Port M'Kaze" not in n.headings


def test_iter_note_paths_skips_ignored_dirs(tmp_path):
    _write(tmp_path / "2. The World" / "a.md", "x")
    _write(tmp_path / ".obsidian" / "config.md", "x")
    _write(tmp_path / "z_Templates" / "Note.md", "x")
    _write(tmp_path / "_inbox" / "draft.md", "x")
    found = {os.path.basename(p) for p in scanner.iter_note_paths(str(tmp_path))}
    assert "a.md" in found
    assert found.isdisjoint({"config.md", "Note.md", "draft.md"})

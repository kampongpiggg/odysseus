"""Vault writer: inbox-only, never-overwrite, dg-publish, link emission (services/vault/writer.py)."""

import os
import re

import yaml

from services.vault import writer


def _vault(tmp_path):
    (tmp_path / ".obsidian").mkdir()
    return str(tmp_path)


def _split(text):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.DOTALL)
    return yaml.safe_load(m.group(1)), m.group(2)


def test_write_draft_lands_in_inbox_with_dg_publish_false(tmp_path):
    root = _vault(tmp_path)
    rel = writer.write_draft(root, "Senator Arianwen Amadeus", "Body text.", {"lorekeeper": True, "target": "NEW"})
    assert rel == "_inbox/Senator Arianwen Amadeus.md"

    full = os.path.join(root, "_inbox", "Senator Arianwen Amadeus.md")
    fm, body = _split(open(full, encoding="utf-8").read())
    assert fm["dg-publish"] is False
    assert fm["lorekeeper"] is True
    assert "Body text." in body


def test_never_overwrites_collision_suffix(tmp_path):
    root = _vault(tmp_path)
    r1 = writer.write_draft(root, "Dup", "one")
    r2 = writer.write_draft(root, "Dup", "two")
    r3 = writer.write_draft(root, "Dup", "three")
    assert (r1, r2, r3) == ("_inbox/Dup.md", "_inbox/Dup 1.md", "_inbox/Dup 2.md")
    # the original draft is untouched
    assert "one" in open(os.path.join(root, "_inbox", "Dup.md"), encoding="utf-8").read()


def test_malicious_filename_stays_inside_inbox(tmp_path):
    root = _vault(tmp_path)
    rel = writer.write_draft(root, "../../etc/passwd", "x")
    assert rel.startswith("_inbox/")
    written_dir = os.path.realpath(os.path.dirname(os.path.join(root, rel)))
    assert written_dir == os.path.realpath(os.path.join(root, "_inbox"))
    assert not os.path.exists(os.path.join(os.path.dirname(root), "etc"))


def test_append_to_draft_accretes_section(tmp_path):
    root = _vault(tmp_path)
    rel = writer.write_draft(root, "Maelis", "Lead paragraph.", {"lorekeeper": True})
    out = writer.append_to_draft(root, rel, "## Session 7\nUnmasked as the spymaster.")
    assert out == rel  # same file, not a duplicate
    text = open(os.path.join(root, rel), encoding="utf-8").read()
    assert "Lead paragraph." in text                       # original kept
    assert "## Session 7" in text and "spymaster" in text   # new section appended
    # A second paste keeps growing the one file.
    writer.append_to_draft(root, rel, "## Session 9\nLeft for the Sunken Vault.")
    text = open(os.path.join(root, rel), encoding="utf-8").read()
    assert text.count("## Session ") == 2


def test_append_to_draft_refuses_outside_inbox(tmp_path):
    import pytest
    root = _vault(tmp_path)
    note = tmp_path / "2. The World" / "People"
    note.mkdir(parents=True)
    (note / "Published.md").write_text("# Published\n", encoding="utf-8")
    with pytest.raises(ValueError):
        writer.append_to_draft(root, "2. The World/People/Published.md", "## Nope")
    # Published note is untouched.
    assert open(note / "Published.md", encoding="utf-8").read() == "# Published\n"


def test_append_to_draft_refuses_missing_file(tmp_path):
    import pytest
    root = _vault(tmp_path)
    with pytest.raises(ValueError):
        writer.append_to_draft(root, "_inbox/Ghost.md", "## Nope")


def test_format_wikilink_relative_from_inbox():
    link = writer.format_wikilink("2. The World/People/Vilde Amadeus.md", alias="Vilde", from_rel="_inbox/Draft.md")
    assert link == "[[../2. The World/People/Vilde Amadeus|Vilde]]"


def test_format_embed_relative_from_inbox():
    assert writer.format_embed("z_Attachments/portrait.jpg", from_rel="_inbox/Draft.md") == "![[../z_Attachments/portrait.jpg]]"

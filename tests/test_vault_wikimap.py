"""Wiki map: link/title/alias resolution + incremental update (services/vault/wikimap.py)."""

import os

from services.vault.wikimap import WikiMap


def _write(p, content):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def _vault(tmp_path):
    _write(
        tmp_path / "2. The World" / "People" / "Vilde Amadeus.md",
        "---\naliases: [Alexia]\n---\n# Vilde\nleads [[../Organisations/Cervine Senate|Senate]]",
    )
    _write(tmp_path / "2. The World" / "Organisations" / "Cervine Senate.md", "# Cervine Senate")
    _write(tmp_path / "2. The World" / "People" / "Raphael.md", "# Raphael\nsee [[Vilde Amadeus]]")
    return str(tmp_path)


def test_resolve_relative_path_link(tmp_path):
    wm = WikiMap.build(_vault(tmp_path))
    rel = wm.resolve_link("../Organisations/Cervine Senate", "2. The World/People/Vilde Amadeus.md")
    assert rel == "2. The World/Organisations/Cervine Senate.md"


def test_resolve_bare_title_link(tmp_path):
    wm = WikiMap.build(_vault(tmp_path))
    rel = wm.resolve_link("Vilde Amadeus", "2. The World/People/Raphael.md")
    assert rel == "2. The World/People/Vilde Amadeus.md"


def test_resolve_alias(tmp_path):
    wm = WikiMap.build(_vault(tmp_path))
    assert wm.resolve_name("Alexia") == "2. The World/People/Vilde Amadeus.md"


def test_resolve_unknown_returns_none(tmp_path):
    wm = WikiMap.build(_vault(tmp_path))
    assert wm.resolve_name("Nonexistent") is None


def test_incremental_update_add_then_remove(tmp_path):
    root = _vault(tmp_path)
    wm = WikiMap.build(root)

    newp = tmp_path / "2. The World" / "People" / "Wukong.md"
    _write(newp, "---\naliases: [Brian]\n---\n# Wukong")
    wm.update(root, [str(newp)])
    assert wm.resolve_name("Brian") == "2. The World/People/Wukong.md"

    os.remove(newp)
    wm.update(root, [str(newp)])
    assert wm.resolve_name("Brian") is None

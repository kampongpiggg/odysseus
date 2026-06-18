"""Lorekeeper external style corpus (services/lorekeeper/style_corpus.py)."""

import asyncio

from services.lorekeeper import style_corpus
from services.lorekeeper.generator import _style_refs_block


def test_wikitext_to_text_strips_templates_links_and_markup():
    wt = (
        "{{Infobox Episode\n| Name = X\n| EpNum = 2\n}}\n"
        "'''Broken Wing''' is the [[Campaign Four|second episode]] of "
        "[[Bells Hells]].<ref name=a>cite</ref> They fought {{ep|4x02}} a wyvern.\n"
        "==Synopsis==\nThe party regrouped.\n[[File:4x2.jpg|thumb]]"
    )
    out = style_corpus.wikitext_to_text(wt)
    assert "Infobox" not in out and "{{" not in out
    assert "<ref" not in out and "File:" not in out
    assert "Broken Wing is the second episode of Bells Hells." in out
    assert "They fought a wyvern." in out
    assert "Synopsis" in out and "The party regrouped." in out


def test_get_style_exemplars_caches_and_balances(monkeypatch, tmp_path):
    cache = tmp_path / "style.json"
    monkeypatch.setattr(style_corpus, "_CACHE_PATH", str(cache))

    calls = {"n": 0}

    def fake_fetch(n_fandom=2, n_wikipedia=2, timeout=12.0):
        calls["n"] += 1
        body = "word " * 60  # > 200 chars so it isn't skipped as a stub
        return [
            {"source": "criticalrole.fandom.com", "title": "Ep A", "text": body},
            {"source": "criticalrole.fandom.com", "title": "Ep B", "text": body},
            {"source": "Wikipedia", "title": "Aragorn", "text": body},
        ]

    monkeypatch.setattr(style_corpus, "fetch_corpus", fake_fetch)

    refs = style_corpus.get_style_exemplars(n_fandom=1, n_wikipedia=1)
    # Balanced: one per source, fandom first.
    assert [r["source"] for r in refs] == ["criticalrole.fandom.com", "Wikipedia"]
    assert calls["n"] == 1
    assert cache.exists()

    # Second call within TTL reads the cache — no refetch.
    refs2 = style_corpus.get_style_exemplars(n_fandom=2, n_wikipedia=1)
    assert calls["n"] == 1
    assert [r["source"] for r in refs2] == ["criticalrole.fandom.com", "criticalrole.fandom.com", "Wikipedia"]


def test_get_style_exemplars_degrades_to_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(style_corpus, "_CACHE_PATH", str(tmp_path / "none.json"))
    monkeypatch.setattr(style_corpus, "fetch_corpus", lambda **k: [])
    assert style_corpus.get_style_exemplars() == []


def test_get_style_exemplars_cache_only_never_fetches(monkeypatch, tmp_path):
    """Generation uses allow_fetch=False: cache-only, never pulls fresh articles."""
    monkeypatch.setattr(style_corpus, "_CACHE_PATH", str(tmp_path / "none.json"))

    def boom(**k):
        raise AssertionError("fetch_corpus must not be called in cache-only mode")

    monkeypatch.setattr(style_corpus, "fetch_corpus", boom)
    # Empty cache → returns [] without fetching.
    assert style_corpus.get_style_exemplars(allow_fetch=False) == []


def test_style_refs_block_is_labeled_and_guarded():
    assert _style_refs_block(None) == ""
    assert _style_refs_block([{"source": "Wikipedia", "text": ""}]) == ""
    block = _style_refs_block([{"source": "Wikipedia", "title": "X", "text": "Neutral prose."}])
    assert "STYLE REFERENCE (Wikipedia)" in block
    assert "Do NOT copy their content" in block
    # The recap-vs-diegetic guard must be explicit (episode recaps are OOU).
    assert "in-universe" in block and "episode" in block.lower()
    assert "Neutral prose." in block

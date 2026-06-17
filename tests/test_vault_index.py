"""Vault index: heading-aware chunking (pure) + DM-scoped search (Chroma-guarded)."""

import pytest

from services.vault.index import COLLECTION_BASE, VaultIndex, chunk_markdown
from services.vault.scanner import Note


# ---- pure: no ChromaDB needed ------------------------------------------------

def test_chunk_markdown_splits_on_headings():
    body = "intro text\n## Geography\ngeo info\n## Politics\npol info"
    chunks = chunk_markdown(body)
    headings = [h for h, _ in chunks]
    assert "Geography" in headings and "Politics" in headings
    assert any(h == "" and "intro text" in t for h, t in chunks)


def test_chunk_markdown_size_caps_long_sections():
    body = "## H\n" + ("x" * 4000)
    chunks = chunk_markdown(body, max_chars=1500)
    assert len(chunks) >= 3
    assert all(len(t) <= 1500 for _, t in chunks)


def test_vault_collection_is_separate_from_rag():
    from src.rag_vector import COLLECTION_NAME as RAG_NAME

    assert COLLECTION_BASE != RAG_NAME
    assert COLLECTION_BASE.startswith("odysseus_vault")


# ---- Chroma-backed: skipped when ChromaDB is unreachable ---------------------

def _index_or_skip() -> VaultIndex:
    idx = VaultIndex()
    if not idx.healthy:
        pytest.skip("ChromaDB not reachable")
    return idx


def _note(rel_path, title, body, is_dm=False):
    return Note(rel_path=rel_path, abs_path=rel_path, title=title, body=body, is_dm=is_dm)


def test_search_excludes_dm_by_default():
    idx = _index_or_skip()
    try:
        idx.reindex_all([
            _note("2. The World/People/Vilde.md", "Vilde", "Vilde Amadeus is heir to the Senate."),
            _note("0. DM Centre/Secret.md", "Secret", "Vilde is secretly a wood elf.", is_dm=True),
        ])
        paths = {h["metadata"]["vault_path"] for h in idx.search("Vilde", k=5)}
        assert "2. The World/People/Vilde.md" in paths
        assert "0. DM Centre/Secret.md" not in paths

        dm_paths = {h["metadata"]["vault_path"] for h in idx.search("Vilde", k=5, include_dm=True)}
        assert "0. DM Centre/Secret.md" in dm_paths
    finally:
        idx.clear()

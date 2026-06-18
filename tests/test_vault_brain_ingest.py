"""Vault → Brain ingestion (services/vault/brain_ingest.py)."""

import asyncio
import uuid

from services.vault import brain_ingest
from services.vault.brain_ingest import extract_note_facts, ingest_vault_to_brain
from services.vault.scanner import Note


def _run(coro):
    return asyncio.run(coro)


def _stub_llm(reply):
    async def _llm(messages):
        return reply
    return _llm


class _FakeMemory:
    """Minimal stand-in for MemoryManager."""
    def __init__(self, entries=None):
        self.entries = list(entries or [])
        self.saved = None

    def load_all(self):
        return list(self.entries)

    def find_duplicates(self, text, entries=None):
        pool = entries if entries is not None else self.entries
        t = text.strip().lower()
        return [e for e in pool if e["text"].lower() == t]

    def add_entry(self, text, source="user", category="fact", owner=None):
        e = {"id": str(uuid.uuid4()), "text": text.strip(), "source": source, "category": category, "uses": 0}
        if owner:
            e["owner"] = owner
        return e

    def save(self, entries):
        self.saved = list(entries)
        self.entries = list(entries)


def test_extract_note_facts_parses_and_caps():
    reply = """[
      {"text": "Maelis was the exiled heir of House Vandren.", "category": "lore"},
      {"text": "Maelis was the exiled heir of House Vandren.", "category": "lore"},
      {"text": "x", "category": "lore"},
      {"text": "Port M'Kaze was a free harbour on the Lucidian coast.", "category": "lore"}
    ]"""
    facts = _run(extract_note_facts("Maelis", "body", _stub_llm(reply)))
    texts = [f["text"] for f in facts]
    assert "Maelis was the exiled heir of House Vandren." in texts  # near-dupe still kept (distinct string)
    assert "x" not in texts                       # too short, dropped
    assert all(f["category"] == "lore" for f in facts)


def test_extract_note_facts_empty_body_and_bad_json():
    assert _run(extract_note_facts("T", "", _stub_llm("[]"))) == []
    assert _run(extract_note_facts("T", "body", _stub_llm("not json"))) == []


def _note(rel_path, title, body, is_dm=False):
    return Note(rel_path=rel_path, abs_path="/" + rel_path, title=title,
                area=rel_path.split("/")[0], body=body, is_dm=is_dm)


def test_ingest_adds_dedupes_and_records_provenance(monkeypatch):
    notes = [
        _note("2. The World/People/Maelis.md", "Maelis", "She was an exiled heir."),
        _note("0. DM Centre/Twist.md", "Twist", "Secret villain.", is_dm=True),  # DM-only, skipped
    ]
    monkeypatch.setattr(brain_ingest, "scan_vault", lambda root: notes, raising=False)
    # scan_vault is imported inside the function; patch the source module too.
    import services.vault.scanner as scanner
    monkeypatch.setattr(scanner, "scan_vault", lambda root: notes)

    mem = _FakeMemory(entries=[{"id": "1", "text": "She was an exiled heir.", "owner": "u"}])  # pre-existing dupe
    llm = _stub_llm('[{"text": "Maelis ruled the city of Vand.", "category": "lore"}, '
                    '{"text": "She was an exiled heir.", "category": "lore"}]')

    res = _run(ingest_vault_to_brain("/vault", llm, mem, memory_vector=None, owner="u", max_notes=10))

    assert res["scanned"] == 1                 # DM note excluded by default
    assert res["added"] == 1                    # the duplicate "exiled heir" fact skipped
    added = [e for e in mem.saved if e.get("source") == "vault"]
    assert len(added) == 1
    assert added[0]["text"] == "Maelis ruled the city of Vand."
    assert added[0]["source_note"] == "2. The World/People/Maelis.md"
    assert added[0]["category"] == "lore"
    assert added[0]["owner"] == "u"


def test_ingest_include_dm_reads_dm_notes(monkeypatch):
    notes = [_note("0. DM Centre/Twist.md", "Twist", "The lich was the mayor.", is_dm=True)]
    import services.vault.scanner as scanner
    monkeypatch.setattr(scanner, "scan_vault", lambda root: notes)
    mem = _FakeMemory()
    llm = _stub_llm('[{"text": "The mayor was secretly a lich.", "category": "lore"}]')
    res = _run(ingest_vault_to_brain("/vault", llm, mem, owner="u", include_dm=True, max_notes=10))
    assert res["scanned"] == 1 and res["added"] == 1

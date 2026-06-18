"""Style → Brain: distillation, storage, generator use, and chat scoping."""

import asyncio
import uuid

from services.lorekeeper import style_corpus, style_learn
from services.lorekeeper.generator import GeneratedDraft, _style_rules_block, generate_draft
from services.lorekeeper.planner import plan_edits
from services.lorekeeper.extract import ExtractedEntity
from services.vault.wikimap import WikiMap


def _run(coro):
    return asyncio.run(coro)


def _stub_llm(reply):
    async def _llm(messages):
        return reply
    return _llm


class _FakeMemory:
    def __init__(self, entries=None):
        self.entries = list(entries or [])
        self.saved = None

    def load_all(self):
        return list(self.entries)

    def add_entry(self, text, source="user", category="fact", owner=None):
        e = {"id": str(uuid.uuid4()), "text": text.strip(), "source": source, "category": category, "uses": 0}
        if owner:
            e["owner"] = owner
        return e

    def save(self, entries):
        self.saved = list(entries)
        self.entries = list(entries)


class _FakeVector:
    healthy = True
    def __init__(self):
        self.added = []
    def add(self, mid, text):
        self.added.append((mid, text))


def test_distill_style_rules_parses_dedupes_caps():
    reply = '["Open with a one-sentence definition.", "Open with a one-sentence definition.", "x", "Use a neutral, past-tense register."]'
    rules = _run(style_corpus.distill_style_rules(_stub_llm(reply), [{"source": "Wikipedia", "text": "ref"}], max_rules=6))
    assert rules == ["Open with a one-sentence definition.", "Use a neutral, past-tense register."]


def test_distill_empty_when_no_exemplars():
    assert _run(style_corpus.distill_style_rules(_stub_llm("[]"), [])) == []


def test_style_rules_block_render_and_guard():
    assert _style_rules_block(None) == ""
    assert _style_rules_block(["  "]) == ""
    block = _style_rules_block(["Open with a definition.", "Stay neutral."])
    assert "- Open with a definition." in block and "- Stay neutral." in block
    assert "in-universe" in block


def test_source_mix_shifts_to_vault_over_time():
    small = style_learn._source_mix(2)
    mid = style_learn._source_mix(40)
    big = style_learn._source_mix(200)
    # External (fandom + wiki) shrinks as the vault grows; vault exemplars grow.
    assert (small[1] + small[2]) > (mid[1] + mid[2]) >= (big[1] + big[2])
    assert big[1] == 0 and big[2] == 0    # mature vault: house style only
    assert big[0] >= small[0]             # more vault exemplars over time


def test_learn_style_to_brain_saves_scoped_style_memories(monkeypatch):
    monkeypatch.setattr(style_corpus, "get_style_exemplars",
                        lambda n_fandom=2, n_wikipedia=2: [{"source": "Wikipedia", "text": "encyclopedic prose"}])
    # No vault notes → small-vault mix → external sources used.
    monkeypatch.setattr(style_learn, "_scan_player_notes", lambda root: [])

    mem = _FakeMemory(entries=[{"id": "1", "text": "Stay neutral and past-tense.", "category": "style", "owner": "u"}])
    vec = _FakeVector()
    llm = _stub_llm('["Open with a one-sentence definition.", "Stay neutral and past-tense."]')

    res = _run(style_learn.learn_style_to_brain(llm, mem, vec, owner="u", vault_root="/v"))

    assert res["added"] == 1  # the pre-existing identical rule is skipped
    saved_style = [e for e in mem.saved if e.get("category") == "style" and e.get("source") == "style"]
    new = [e for e in saved_style if e["text"] == "Open with a one-sentence definition."]
    assert len(new) == 1
    assert new[0]["style_scope"] == "lorekeeper"
    assert new[0]["owner"] == "u"
    # Style rules must NOT enter the vector index (Lorekeeper-only scope).
    assert vec.added == []


def test_generator_prefers_style_rules_over_refs():
    wm = WikiMap()
    ent = ExtractedEntity(name="New Person", entity_type="People", summary="Appeared.")
    plan = plan_edits([ent], wm, index=None)[0]
    captured = {}

    async def capturing_llm(messages):
        captured["user"] = messages[-1]["content"]
        return "New Person is an NPC."

    _run(generate_draft(
        plan, capturing_llm,
        style_rules=["Open with a one-sentence definition."],
        style_refs=[{"source": "Wikipedia", "title": "X", "text": "RAW EXEMPLAR TEXT"}],
    ))
    assert "Open with a one-sentence definition." in captured["user"]  # rules used
    assert "RAW EXEMPLAR TEXT" not in captured["user"]                 # refs suppressed


def test_chat_context_excludes_style_memories():
    from src.chat_processor import ChatProcessor

    cp = ChatProcessor(None, None, memory_vector=None)
    mems = [
        {"id": "a", "text": "Vermithrax the dragon ruled the northern peaks.", "category": "style"},
        {"id": "b", "text": "Vermithrax the dragon ruled the northern peaks.", "category": "lore"},
        # Filler so 'Vermithrax'/'dragon' are rare (high IDF) and 'b' clears the gate.
        {"id": "c", "text": "The baker sold warm bread in the market square.", "category": "fact"},
        {"id": "d", "text": "Sailors feared the jagged southern reefs.", "category": "fact"},
    ]
    out = cp._hybrid_retrieve("tell me about Vermithrax the dragon of the northern peaks", mems, k=5)
    ids = {m["id"] for m in out}
    assert "a" not in ids        # style memory excluded from chat context
    assert "b" in ids            # ordinary memory still retrievable

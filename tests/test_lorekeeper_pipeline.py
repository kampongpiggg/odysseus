"""Lorekeeper pipeline: extract → plan → generate → service orchestration."""

import asyncio
import os

import pytest

from services.lorekeeper.extract import ExtractedEntity, extract_entities
from services.lorekeeper.generator import GeneratedDraft, finalize_body, generate_draft, rewrite_wikilinks
from services.lorekeeper.jsonparse import parse_json_array
from services.lorekeeper.planner import plan_edits
from services.lorekeeper.templates import infobox_for
from services.vault.scanner import Note
from services.vault.wikimap import WikiMap


def _run(coro):
    return asyncio.run(coro)


def _stub_llm(reply):
    async def _llm(messages):
        return reply
    return _llm


def _add_note(wm, rel_path, title, entity_type, body="", aliases=None, is_dm=False):
    wm.add(Note(
        rel_path=rel_path,
        abs_path="/" + rel_path,
        title=title,
        aliases=aliases or [],
        area=rel_path.split("/")[0],
        entity_type=entity_type,
        is_dm=is_dm,
        body=body,
    ))


# --------------------------------------------------------------------------
# jsonparse
# --------------------------------------------------------------------------

def test_parse_json_array_handles_fences_and_chatter():
    assert parse_json_array('```json\n[{"name": "X"}]\n```') == [{"name": "X"}]
    assert parse_json_array('Sure! ["a", "b"] done') == ["a", "b"]
    assert parse_json_array("[1, 2, 3,]") == [1, 2, 3]   # trailing comma repair
    assert parse_json_array("not json at all") == []


# --------------------------------------------------------------------------
# extract
# --------------------------------------------------------------------------

def test_extract_parses_entities_and_dedupes():
    reply = """[
      {"name": "Vilde", "type": "People", "aliases": ["The Heir", "Vilde"], "summary": "Revealed her parentage."},
      {"name": "Vilde", "type": "People", "summary": "duplicate"},
      {"name": "", "summary": "no name -> dropped"}
    ]"""
    ents = _run(extract_entities("Some recap text.", _stub_llm(reply)))
    assert [e.name for e in ents] == ["Vilde"]
    # Alias equal to the name is stripped; the real alias is kept.
    assert ents[0].aliases == ["The Heir"]
    assert ents[0].entity_type == "People"


def test_extract_empty_recap_skips_llm():
    async def _boom(messages):
        raise AssertionError("LLM should not be called for empty recap")
    assert _run(extract_entities("   ", _boom)) == []


# --------------------------------------------------------------------------
# planner
# --------------------------------------------------------------------------

def test_plan_append_for_existing_entity():
    wm = WikiMap()
    _add_note(wm, "2. The World/People/Arianwen Amadeus.md", "Arianwen Amadeus",
              "People", body="A senator.", aliases=["Senator Amadeus"])
    ent = ExtractedEntity(name="Senator Amadeus", entity_type="People", summary="Voted yes.")
    plan = plan_edits([ent], wm, index=None)[0]
    assert plan.mode == "append"
    assert plan.target_path == "2. The World/People/Arianwen Amadeus.md"
    assert plan.existing_title == "Arianwen Amadeus"
    assert plan.entity_type == "People"


def test_plan_new_uses_type_folder_hint_and_exemplars():
    wm = WikiMap()
    _add_note(wm, "2. The World/People/Existing NPC.md", "Existing NPC", "People",
              body="An example article body.")
    ent = ExtractedEntity(name="Brand New NPC", entity_type="people", summary="Appeared.")
    plan = plan_edits([ent], wm, index=None)[0]
    assert plan.mode == "new"
    assert plan.target_path is None
    assert plan.entity_type == "People"                       # remapped to existing folder leaf
    assert plan.dest_hint == "2. The World/People"
    assert plan.exemplars and "example article body" in plan.exemplars[0]


def test_plan_excludes_dm_notes_from_exemplars():
    wm = WikiMap()
    _add_note(wm, "0. DM Centre/People/Secret.md", "Secret", "People",
              body="hidden", is_dm=True)
    ent = ExtractedEntity(name="Public NPC", entity_type="People", summary="x")
    plan = plan_edits([ent], wm, index=None)[0]
    assert plan.exemplars == []


# --------------------------------------------------------------------------
# generator: link rewriting + draft assembly
# --------------------------------------------------------------------------

def test_rewrite_wikilinks_resolves_known_only():
    wm = WikiMap()
    _add_note(wm, "2. The World/Locations/Port M'Kaze.md", "Port M'Kaze", "Locations")
    body = "The party reached [[Port M'Kaze]] and met [[Unknown Person]]."
    out = rewrite_wikilinks(body, wm, from_rel="_inbox/Vilde.md")
    assert "[[../2. The World/Locations/Port M'Kaze|Port M'Kaze]]" in out
    assert "[[Unknown Person]]" in out                        # unresolved left intact


def test_rewrite_wikilinks_leaves_paths_and_embeds():
    wm = WikiMap()
    _add_note(wm, "2. The World/Locations/Port M'Kaze.md", "Port M'Kaze", "Locations")
    body = "![[Port M'Kaze]] and [[2. The World/Locations/Port M'Kaze]] stay."
    out = rewrite_wikilinks(body, wm, from_rel="_inbox/X.md")
    assert "![[Port M'Kaze]]" in out                          # embed untouched
    assert "[[2. The World/Locations/Port M'Kaze]]" in out    # path-style untouched


def test_generate_new_draft_frontmatter():
    wm = WikiMap()
    ent = ExtractedEntity(name="Vilde", entity_type="People", aliases=["The Heir"],
                          summary="Revealed her parentage.")
    plan = plan_edits([ent], wm, index=None)[0]
    draft = _run(generate_draft(plan, _stub_llm("Vilde is an NPC."), session_label="Session 47"))
    assert draft.mode == "new"
    assert draft.filename == "Vilde"
    assert draft.frontmatter["lorekeeper"] is True
    assert draft.frontmatter["target"] == "NEW"
    assert draft.frontmatter["session"] == "Session 47"
    assert draft.frontmatter["aliases"] == ["The Heir"]
    assert draft.frontmatter["tags"] == ["lorekeeper/draft"]
    assert draft.frontmatter["generated"]  # generation date stamped


def test_infobox_templates_per_type():
    # Each vault type has a distinctive infobox section.
    assert "Basic Information" in infobox_for("People")
    assert "Commerce" in infobox_for("Nations")
    assert "Belligerents" in infobox_for("History")
    assert "General Information" in infobox_for("Others")
    assert infobox_for("people").startswith("> [!infobox]")     # case-insensitive
    assert infobox_for("Unknownish") == infobox_for("Others")   # fallback
    assert infobox_for("") is None


def test_new_article_prompt_includes_infobox():
    wm = WikiMap()
    _add_note(wm, "2. The World/People/Existing.md", "Existing", "People", body="x")
    ent = ExtractedEntity(name="New Person", entity_type="People", summary="Appeared.")
    plan = plan_edits([ent], wm, index=None)[0]
    captured = {}

    async def capturing_llm(messages):
        captured["user"] = messages[-1]["content"]
        return "New Person is an NPC."

    _run(generate_draft(plan, capturing_llm))
    assert "[!infobox]" in captured["user"]                     # template injected
    assert "Basic Information" in captured["user"]              # the People variant


def test_finalize_links_relative_to_destination():
    wm = WikiMap()
    _add_note(wm, "2. The World/Locations/Port.md", "Port", "Locations")
    # A NEW People article destined for 2. The World/People/.
    draft = GeneratedDraft(
        title="Hero", filename="Hero", body="Met at [[Port]].",
        mode="new", entity_type="People", dest_hint="2. The World/People",
    )
    out = finalize_body(draft, wm)
    # Relative to the People folder, not _inbox: People -> Locations is ../Locations.
    assert "[[../Locations/Port|Port]]" in out


def test_generate_append_draft_marks_target():
    wm = WikiMap()
    _add_note(wm, "2. The World/People/Vilde.md", "Vilde", "People", body="An heir.")
    ent = ExtractedEntity(name="Vilde", entity_type="People", summary="Did a thing.")
    plan = plan_edits([ent], wm, index=None)[0]
    draft = _run(generate_draft(plan, _stub_llm("## New development\nDetails."),
                                session_label="Session 47"))
    assert draft.mode == "append"
    assert draft.target_path == "2. The World/People/Vilde.md"
    assert "addition" in draft.filename
    assert draft.frontmatter["lorekeeper"] is True
    assert draft.frontmatter["target"] == "Vilde"
    assert draft.frontmatter["target_section"] == "New development"  # parsed from body
    assert draft.frontmatter["appends_to"] == "2. The World/People/Vilde.md"


# --------------------------------------------------------------------------
# service: end-to-end with a temp vault + stub LLM
# --------------------------------------------------------------------------

def _make_vault(tmp_path):
    (tmp_path / ".obsidian").mkdir()
    people = tmp_path / "2. The World" / "People"
    people.mkdir(parents=True)
    (people / "Existing NPC.md").write_text(
        "---\ntitle: Existing NPC\n---\n# Existing NPC\nAn example.\n", encoding="utf-8"
    )
    return str(tmp_path)


def test_service_run_writes_draft(tmp_path):
    from services.lorekeeper.service import LorekeeperService

    vault = _make_vault(tmp_path)

    async def routing_llm(messages):
        user = messages[-1]["content"]
        if "Return ONLY a JSON array" in user:
            return '[{"name": "Brand New Hero", "type": "People", "summary": "Saved the town."}]'
        return "Brand New Hero is a heroic NPC who [[Existing NPC]] admires."

    result = _run(LorekeeperService(routing_llm).run(
        "## Session 1\nThe party met the Brand New Hero.",
        vault_root=vault, owner="tester", session_label="Session 1",
    ))

    assert result.entity_count == 1
    assert len(result.drafts) == 1
    draft = result.drafts[0]
    assert draft.mode == "new"
    assert draft.vault_path.startswith("_inbox/")

    written = os.path.join(vault, draft.vault_path)
    assert os.path.exists(written)
    content = open(written, encoding="utf-8").read()
    assert "dg-publish: false" in content                     # never auto-publish
    assert "lorekeeper/draft" in content
    # Links are rewritten relative to the DESTINATION (2. The World/People/), not
    # _inbox/, so they survive filing. Same folder as Existing NPC → bare leaf.
    assert "[[Existing NPC|Existing NPC]]" in content


def test_service_no_entities_returns_message(tmp_path):
    from services.lorekeeper.service import LorekeeperService

    vault = _make_vault(tmp_path)
    result = _run(LorekeeperService(_stub_llm("[]")).run("Nothing notable.", vault_root=vault))
    assert result.drafts == []
    assert "No article-worthy" in result.message

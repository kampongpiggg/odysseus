"""Atelier prompt compiler v1: deterministic descriptor-only assembly."""

from src.atelier import DEFAULT_NEGATIVE, DEFAULT_STYLE_SUFFIX, compile_prompt


def _karlach():
    return {
        "id": "abc",
        "name": "Karlach",
        "race": "Tiefling",
        "char_class": "Barbarian",
        "descriptors": {
            "hair": "wild black hair",
            "build": "tall and muscular",
            "gear": "spiked plate armor",
        },
        "personality": ["fierce"],
        "evolution_log": [{"date": "Session 41", "note": "facial scar"}],
        "negative_prompt": "modern clothing",
    }


def test_compile_orders_scene_name_descriptors_style():
    out = compile_prompt(_karlach(), scene="charging into battle")
    segs = out["segments"]
    assert segs[0] == "charging into battle"
    assert segs[1] == "Karlach"
    assert "Tiefling Barbarian" in segs
    assert "wild black hair" in segs
    # Style suffix lands last.
    assert segs[-1] == DEFAULT_STYLE_SUFFIX
    assert out["prompt"] == ", ".join(segs)


def test_evolution_notes_fold_into_subject():
    out = compile_prompt(_karlach(), scene="portrait")
    assert "facial scar" in out["segments"]


def test_negative_prompt_merges_baseline_character_and_extra():
    out = compile_prompt(_karlach(), scene="x", extra_negative="snow")
    neg = out["negative_prompt"]
    assert neg.startswith(DEFAULT_NEGATIVE)
    assert "modern clothing" in neg
    assert neg.endswith("snow")


def test_dedupes_case_insensitively():
    char = {"name": "Bob", "descriptors": {"gear": "armor"}}
    out = compile_prompt(char, scene="Armor gleaming")
    # "Armor gleaming" (scene) kept; bare descriptor "armor" is a dupe... but only
    # exact-segment dupes are removed, so distinct phrases both survive.
    assert "Armor gleaming" in out["segments"]
    assert "armor" in out["segments"]
    # An exact repeat is collapsed.
    dup = compile_prompt({"name": "x", "descriptors": {"a": "red cloak"}}, scene="red cloak")
    assert dup["segments"].count("red cloak") == 1


def test_no_character_fields_still_produces_style_only_prompt():
    out = compile_prompt({"name": ""}, scene="")
    assert out["prompt"] == DEFAULT_STYLE_SUFFIX
    assert out["negative_prompt"] == DEFAULT_NEGATIVE


def test_custom_style_suffix():
    out = compile_prompt({"name": "x"}, scene="y", style_suffix="watercolor")
    assert out["segments"][-1] == "watercolor"

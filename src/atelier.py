"""
src/atelier.py

Atelier prompt compiler (v1) — turn a character bible + a scene request into a
ready-to-generate image prompt. Deterministic, descriptor-only assembly: it reads
the structured appearance record so the character stays on-model, frames it in the
requested scene, and appends a painterly-realism style suffix plus a curated
negative prompt.

No LoRA trigger word yet — character identity is carried entirely by the bible
descriptors here. Once a style LoRA exists (Phase 3) its trigger word slots in via
``style_suffix`` / a future ``LoraModel`` lookup, without changing callers.

Pure functions only (no DB / network), so the assembly is unit-testable; character
resolution (loose reference → bible row) lives in the routes layer.
"""

from __future__ import annotations

from typing import Any, Dict, List

from services.atelier.bible import DESCRIPTOR_KEYS, _clean_str

# Painterly-realism D&D look. Becomes the home for a style-LoRA trigger word later.
DEFAULT_STYLE_SUFFIX = (
    "painterly realism, oil painting texture, dramatic cinematic lighting, "
    "richly detailed fantasy illustration, artstation, masterpiece"
)

# Curated baseline negatives for the SDXL painterly look; per-character notes and
# a caller's extras are appended on top.
DEFAULT_NEGATIVE = (
    "lowres, bad anatomy, bad hands, extra fingers, missing fingers, deformed, "
    "mutated, disfigured, blurry, watermark, signature, text, jpeg artifacts, "
    "cropped, out of frame, cartoon, anime, 3d render, plastic skin"
)


def _subject_phrases(character: Dict[str, Any]) -> List[str]:
    """Descriptor phrases that keep the character on-model, in a stable order:
    lineage, the conventional descriptor keys, then any extra descriptor keys,
    then accrued appearance changes from the evolution log."""
    phrases: List[str] = []

    lineage = " ".join(
        p for p in (_clean_str(character.get("race")), _clean_str(character.get("char_class"))) if p
    )
    if lineage:
        phrases.append(lineage)

    descriptors = character.get("descriptors") or {}
    if isinstance(descriptors, dict):
        ordered = [k for k in DESCRIPTOR_KEYS if descriptors.get(k)]
        ordered += [k for k in descriptors if k not in DESCRIPTOR_KEYS and descriptors.get(k)]
        for key in ordered:
            phrases.append(_clean_str(descriptors[key]))

    # Evolution-log notes describe permanent appearance changes ("gained facial
    # scar") — they ARE current state, so fold them into the subject.
    for entry in (character.get("evolution_log") or []):
        if isinstance(entry, dict):
            note = _clean_str(entry.get("note"))
            if note:
                phrases.append(note)

    return [p for p in phrases if p]


def compile_prompt(
    character: Dict[str, Any],
    scene: str = "",
    *,
    style_suffix: str = DEFAULT_STYLE_SUFFIX,
    extra_negative: str = "",
) -> Dict[str, Any]:
    """Assemble a positive/negative prompt pair from a character bible and scene.

    Args:
        character: a bible dict (see :func:`services.atelier.bible.character_to_dict`).
        scene: free-text action/setting, e.g. "charging into battle, snowy ridge".
        style_suffix: trailing style tokens; defaults to the painterly-realism look.
        extra_negative: caller-supplied negative tokens appended to the baseline.

    Returns a dict with ``prompt``, ``negative_prompt``, and the ``segments`` used
    (handy for the UI to show how the prompt was built).
    """
    name = _clean_str(character.get("name"))
    scene = _clean_str(scene)

    segments: List[str] = []
    if scene:
        segments.append(scene)
    if name:
        segments.append(name)
    segments.extend(_subject_phrases(character))
    style = _clean_str(style_suffix)
    if style:
        segments.append(style)

    # De-dupe case-insensitively while preserving order (a descriptor and the
    # scene can repeat a word like "armor"; keep the first occurrence).
    seen = set()
    deduped: List[str] = []
    for seg in segments:
        key = seg.lower()
        if seg and key not in seen:
            seen.add(key)
            deduped.append(seg)

    negatives = [DEFAULT_NEGATIVE]
    char_negative = _clean_str(character.get("negative_prompt"))
    if char_negative:
        negatives.append(char_negative)
    extra = _clean_str(extra_negative)
    if extra:
        negatives.append(extra)

    return {
        "prompt": ", ".join(deduped),
        "negative_prompt": ", ".join(negatives),
        "segments": deduped,
    }

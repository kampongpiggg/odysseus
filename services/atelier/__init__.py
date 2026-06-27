"""Atelier — local image generation + the character "bible" (D&D refactor, Phase 2).

This package currently ships the backend-first slice: a structured, persistent
appearance record per character (:mod:`services.atelier.bible`), a ChromaDB index
for loose-reference retrieval (:mod:`services.atelier.bible_vector`), and a
deterministic prompt compiler (:mod:`services.atelier.compiler`). The serving
backend (ComfyUI / SDXL) and the style LoRA come in later slices.
"""

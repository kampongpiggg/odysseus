"""Atelier image serving (D&D refactor, Phase 2).

A small backend-adapter layer so the prompt compiler's output can be rendered
locally. The first backend is **ComfyUI** (:mod:`services.imagegen.comfy`),
driven over its HTTP API with a programmatically built SDXL workflow
(:mod:`services.imagegen.workflow`) that supports optional LoRA stacking. The
service (:mod:`services.imagegen.service`) selects a backend from settings, runs
a generation, and lands the result in the existing Gallery.

Designed to fit alongside the legacy OpenAI-compatible path
(``mcp_servers/image_gen_server.py``), which can become a second backend later.
"""

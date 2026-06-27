"""
services/imagegen/comfy.py

ComfyUI backend: drive a local ComfyUI over its HTTP API. Queue a programmatically
built SDXL workflow (``POST /prompt``), wait for it on the history endpoint, then
fetch the produced image bytes (``GET /view``). No websocket — polling ``/history``
is simpler and robust enough for single-image Atelier renders.

Chosen for local control + LoRA stacking on the 8GB-VRAM target box; the heavy
lifting (VRAM management, sampler impls) lives in ComfyUI, not here.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Tuple

from services.imagegen.base import GenImage, GenResult, GenSpec, ImageBackend
from services.imagegen.workflow import build_sdxl_workflow

logger = logging.getLogger(__name__)


class ComfyBackend(ImageBackend):
    name = "comfy"

    def __init__(self, base_url: str, *, poll_interval: float = 1.5, max_wait: float = 240.0,
                 client_factory=None):
        self.base_url = (base_url or "").rstrip("/")
        self.poll_interval = poll_interval
        self.max_wait = max_wait
        # Injectable for tests (e.g. an httpx.MockTransport client); defaults to a
        # real AsyncClient with sensible image-gen timeouts.
        self._client_factory = client_factory

    def _make_client(self):
        if self._client_factory is not None:
            return self._client_factory()
        import httpx
        timeout = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)
        return httpx.AsyncClient(timeout=timeout)

    async def health(self) -> Tuple[bool, str]:
        if not self.base_url:
            return False, "ComfyUI URL is not configured."
        try:
            async with self._make_client() as client:
                resp = await client.get(self.base_url + "/system_stats")
            if resp.status_code == 200:
                return True, ""
            return False, f"ComfyUI returned HTTP {resp.status_code}"
        except Exception as e:
            return False, f"Cannot reach ComfyUI at {self.base_url}: {e}"

    async def generate(self, spec: GenSpec) -> GenResult:
        if not self.base_url:
            raise RuntimeError("ComfyUI URL is not configured.")

        seed = spec.resolved_seed()
        graph = build_sdxl_workflow(spec, seed)
        client_id = uuid.uuid4().hex

        async with self._make_client() as client:
            prompt_id = await self._queue(client, graph, client_id)
            entry = await self._await_history(client, prompt_id)
            images = await self._fetch_images(client, entry)

        if not images:
            raise RuntimeError("ComfyUI completed but returned no images.")
        return GenResult(images=images, seed=seed, model=spec.checkpoint, backend=self.name)

    # ------------------------------------------------------------------

    async def _queue(self, client, graph, client_id: str) -> str:
        resp = await client.post(self.base_url + "/prompt", json={"prompt": graph, "client_id": client_id})
        if resp.status_code != 200:
            raise RuntimeError(f"ComfyUI rejected the workflow (HTTP {resp.status_code}): {resp.text[:400]}")
        data = resp.json()
        node_errors = data.get("node_errors") or {}
        if node_errors:
            raise RuntimeError(f"ComfyUI workflow has errors: {node_errors}")
        prompt_id = data.get("prompt_id")
        if not prompt_id:
            raise RuntimeError("ComfyUI did not return a prompt_id.")
        return prompt_id

    async def _await_history(self, client, prompt_id: str) -> dict:
        """Poll /history/{id} until the job appears (it's added only once
        execution finishes). Raise on ComfyUI-reported failure or timeout."""
        deadline = time.monotonic() + self.max_wait
        while time.monotonic() < deadline:
            resp = await client.get(self.base_url + f"/history/{prompt_id}")
            if resp.status_code == 200:
                hist = resp.json() or {}
                entry = hist.get(prompt_id)
                if entry:
                    status = entry.get("status") or {}
                    if status.get("status_str") == "error":
                        raise RuntimeError(f"ComfyUI generation failed: {self._error_detail(status)}")
                    return entry
            await asyncio.sleep(self.poll_interval)
        raise TimeoutError(f"ComfyUI did not finish within {self.max_wait:.0f}s.")

    @staticmethod
    def _error_detail(status: dict) -> str:
        for kind, payload in status.get("messages", []) or []:
            if kind == "execution_error" and isinstance(payload, dict):
                return payload.get("exception_message") or str(payload)
        return status.get("status_str", "unknown error")

    async def _fetch_images(self, client, entry: dict) -> list:
        out: list = []
        outputs = entry.get("outputs") or {}
        for node_output in outputs.values():
            for img in (node_output.get("images") or []):
                # Skip temp/preview images; keep saved outputs.
                if img.get("type") not in (None, "output"):
                    continue
                params = {
                    "filename": img.get("filename", ""),
                    "subfolder": img.get("subfolder", ""),
                    "type": img.get("type", "output"),
                }
                resp = await client.get(self.base_url + "/view", params=params)
                if resp.status_code == 200 and resp.content:
                    ext = (img.get("filename", "").rsplit(".", 1)[-1] or "png").lower()
                    out.append(GenImage(data=resp.content, ext=ext))
                else:
                    logger.warning("ComfyUI /view failed for %s (HTTP %s)", params, resp.status_code)
        return out

"""
services/imagegen/service.py

Orchestrates image serving: read the configured backend + defaults from settings,
build a :class:`GenSpec`, render it, and land the result in the existing Gallery
(``data/generated_images/`` + a ``GalleryImage`` row), optionally filed into an
album. Returns lightweight dicts the API/UI can render.

Backend selection is settings-driven (``imagegen_backend``); ComfyUI is the only
backend implemented today. The backend is injectable so the service is testable
with a fake renderer and no running ComfyUI.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

from services.imagegen.base import MAX_DIMENSION, GenSpec, ImageBackend, LoraSpec

logger = logging.getLogger(__name__)

# Settings keys (global / admin — these describe the machine's ComfyUI install).
SETTING_BACKEND = "imagegen_backend"
SETTING_COMFY_URL = "comfy_url"
SETTING_CHECKPOINT = "comfy_checkpoint"
SETTING_SAMPLER = "comfy_sampler"
SETTING_SCHEDULER = "comfy_scheduler"
SETTING_STEPS = "comfy_steps"
SETTING_CFG = "comfy_cfg"
SETTING_LORA = "comfy_lora"
SETTING_LORA_WEIGHT = "comfy_lora_weight"
SETTING_WIDTH = "comfy_width"
SETTING_HEIGHT = "comfy_height"

DEFAULTS = {
    SETTING_BACKEND: "comfy",
    SETTING_COMFY_URL: "http://127.0.0.1:8188",
    SETTING_CHECKPOINT: "",
    SETTING_SAMPLER: "dpmpp_2m",
    SETTING_SCHEDULER: "karras",
    SETTING_STEPS: 28,
    SETTING_CFG: 6.0,
    SETTING_LORA: "",
    SETTING_LORA_WEIGHT: 0.8,
    SETTING_WIDTH: 1024,
    SETTING_HEIGHT: 1024,
}


def _get(key: str):
    from src.settings import get_setting
    return get_setting(key, DEFAULTS.get(key))


def _as_int(v, fallback: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return fallback


def _as_float(v, fallback: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return fallback


def _clamp_dim(v: int) -> int:
    """Clamp to the SDXL ceiling and round to a multiple of 8 (sampler needs it)."""
    v = max(256, min(int(v), MAX_DIMENSION))
    return v - (v % 8)


def make_backend() -> ImageBackend:
    """Construct the configured backend. Raises if it can't be built."""
    backend = (str(_get(SETTING_BACKEND)) or "comfy").lower()
    if backend == "comfy":
        from services.imagegen.comfy import ComfyBackend
        url = str(_get(SETTING_COMFY_URL) or "").strip()
        if not url:
            raise RuntimeError("ComfyUI URL is not configured (set comfy_url in Settings).")
        return ComfyBackend(url)
    raise RuntimeError(f"Unknown image backend '{backend}'.")


def build_spec(prompt: str, negative_prompt: str = "", overrides: Optional[Dict[str, Any]] = None) -> GenSpec:
    """Build a :class:`GenSpec` from settings defaults + optional per-request
    overrides (``width``/``height``/``steps``/``cfg``/``seed``)."""
    overrides = overrides or {}
    checkpoint = str(_get(SETTING_CHECKPOINT) or "").strip()
    loras: List[LoraSpec] = []
    lora_name = str(_get(SETTING_LORA) or "").strip()
    if lora_name:
        loras.append(LoraSpec(name=lora_name, weight=_as_float(_get(SETTING_LORA_WEIGHT), 0.8)))

    return GenSpec(
        prompt=prompt,
        negative_prompt=negative_prompt,
        width=_clamp_dim(_as_int(overrides.get("width", _get(SETTING_WIDTH)), 1024)),
        height=_clamp_dim(_as_int(overrides.get("height", _get(SETTING_HEIGHT)), 1024)),
        steps=max(1, _as_int(overrides.get("steps", _get(SETTING_STEPS)), 28)),
        cfg=_as_float(overrides.get("cfg", _get(SETTING_CFG)), 6.0),
        sampler=str(_get(SETTING_SAMPLER) or "dpmpp_2m"),
        scheduler=str(_get(SETTING_SCHEDULER) or "karras"),
        seed=_as_int(overrides.get("seed", -1), -1),
        checkpoint=checkpoint,
        loras=loras,
    )


def config_status() -> Dict[str, Any]:
    """Cheap, non-rendering readiness snapshot for the UI."""
    backend = (str(_get(SETTING_BACKEND)) or "comfy").lower()
    checkpoint = str(_get(SETTING_CHECKPOINT) or "").strip()
    return {
        "backend": backend,
        "comfy_url": str(_get(SETTING_COMFY_URL) or ""),
        "checkpoint": checkpoint,
        "checkpoint_configured": bool(checkpoint),
        "lora": str(_get(SETTING_LORA) or ""),
    }


class ImageGenService:
    """Render a prompt and persist the result into the Gallery."""

    def __init__(self, backend: Optional[ImageBackend] = None, session_factory=None):
        self._backend = backend
        self._session_factory = session_factory

    def _session(self):
        if self._session_factory is not None:
            return self._session_factory()
        from core.database import SessionLocal
        return SessionLocal()

    def _resolve_backend(self) -> ImageBackend:
        return self._backend or make_backend()

    async def generate(
        self,
        prompt: str,
        negative_prompt: str = "",
        *,
        owner: str = "",
        album_id: Optional[str] = None,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        if not (prompt or "").strip():
            raise ValueError("A prompt is required to generate an image.")
        spec = build_spec(prompt, negative_prompt, overrides)
        if not spec.checkpoint:
            raise RuntimeError("No base checkpoint configured (set comfy_checkpoint in Settings).")

        backend = self._resolve_backend()
        result = await backend.generate(spec)

        saved: List[Dict[str, Any]] = []
        size = f"{spec.width}x{spec.height}"
        for image in result.images:
            saved.append(self._persist(
                image, prompt=prompt, model=result.model, size=size,
                owner=owner, album_id=album_id, seed=result.seed,
            ))
        return saved

    # ------------------------------------------------------------------

    def _persist(self, image, *, prompt, model, size, owner, album_id, seed) -> Dict[str, Any]:
        from src.generated_images import GENERATED_IMAGE_DIR

        ext = image.ext if image.ext in ("png", "jpg", "jpeg", "webp") else "png"
        filename = f"{uuid.uuid4().hex}.{ext}"
        GENERATED_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        (GENERATED_IMAGE_DIR / filename).write_bytes(image.data)

        width, height, file_size = self._image_meta(image.data, size)
        row_id = str(uuid.uuid4())
        try:
            from core.database import GalleryImage
            db = self._session()
            try:
                db.add(GalleryImage(
                    id=row_id,
                    filename=filename,
                    prompt=prompt,
                    model=model or "",
                    size=size,
                    owner=owner or None,
                    album_id=album_id,
                    width=width,
                    height=height,
                    file_size=file_size,
                ))
                db.commit()
            finally:
                db.close()
        except Exception as e:
            logger.warning("imagegen: gallery row insert failed for %s: %s", filename, e)

        return {
            "id": row_id,
            "filename": filename,
            "url": f"/api/generated-image/{filename}",
            "seed": seed,
            "model": model or "",
            "size": size,
            "album_id": album_id,
        }

    @staticmethod
    def _image_meta(data: bytes, size: str):
        """Best-effort (width, height, file_size); dimensions fall back to the
        requested size if PIL isn't available."""
        file_size = len(data)
        try:
            import io
            from PIL import Image
            with Image.open(io.BytesIO(data)) as im:
                return im.width, im.height, file_size
        except Exception:
            try:
                w, h = (int(x) for x in size.split("x", 1))
                return w, h, file_size
            except Exception:
                return None, None, file_size


def ensure_album(owner: str, name: str, session_factory=None) -> Optional[str]:
    """Find-or-create an owner-scoped gallery album by name; returns its id.

    Used to file a character's renders into a per-character album. Best-effort:
    returns None on any failure so generation still succeeds un-filed."""
    name = (name or "").strip()
    if not name:
        return None
    try:
        from core.database import GalleryAlbum, SessionLocal
        db = (session_factory or SessionLocal)()
        try:
            row = (
                db.query(GalleryAlbum)
                .filter(GalleryAlbum.owner == (owner or None), GalleryAlbum.name == name)
                .first()
            )
            if row is None:
                row = GalleryAlbum(id=str(uuid.uuid4()), name=name, owner=owner or None)
                db.add(row)
                db.commit()
            return row.id
        finally:
            db.close()
    except Exception as e:
        logger.warning("imagegen: ensure_album failed for %s: %s", name, e)
        return None

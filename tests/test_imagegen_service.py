"""ImageGenService: spec building, gallery persistence, and album ensure."""

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import Base, GalleryImage
from services.imagegen import service as svc_mod
from services.imagegen.base import GenImage, GenResult, ImageBackend
from services.imagegen.service import ImageGenService, build_spec, ensure_album

PNG = b"\x89PNG\r\n\x1a\nFAKEPNGDATA"


class _FakeBackend(ImageBackend):
    name = "fake"

    def __init__(self):
        self.seen = None

    async def generate(self, spec):
        self.seen = spec
        return GenResult(images=[GenImage(data=PNG, ext="png")], seed=123,
                         model=spec.checkpoint, backend=self.name)

    async def health(self):
        return True, ""


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture
def settings(monkeypatch):
    cfg = {
        svc_mod.SETTING_BACKEND: "comfy",
        svc_mod.SETTING_CHECKPOINT: "sdxl.safetensors",
        svc_mod.SETTING_SAMPLER: "dpmpp_2m",
        svc_mod.SETTING_SCHEDULER: "karras",
        svc_mod.SETTING_STEPS: 28,
        svc_mod.SETTING_CFG: 6.0,
        svc_mod.SETTING_LORA: "",
        svc_mod.SETTING_LORA_WEIGHT: 0.8,
        svc_mod.SETTING_WIDTH: 1024,
        svc_mod.SETTING_HEIGHT: 1024,
    }
    monkeypatch.setattr(svc_mod, "_get", lambda key: cfg.get(key, svc_mod.DEFAULTS.get(key)))
    return cfg


def _run(coro):
    return asyncio.run(coro)


def test_build_spec_applies_defaults_and_clamps(settings):
    spec = build_spec("hero", "blurry", overrides={"width": 4000, "height": 999})
    assert spec.checkpoint == "sdxl.safetensors"
    assert spec.width == 1536          # clamped to MAX_DIMENSION
    assert spec.height == 992          # 999 rounded down to a multiple of 8
    assert spec.steps == 28 and spec.cfg == 6.0


def test_build_spec_includes_configured_lora(settings):
    settings[svc_mod.SETTING_LORA] = "dndpainterly.safetensors"
    spec = build_spec("hero")
    assert len(spec.loras) == 1
    assert spec.loras[0].name == "dndpainterly.safetensors"
    assert spec.loras[0].weight == 0.8


def test_generate_persists_to_gallery(settings, session_factory, monkeypatch, tmp_path):
    monkeypatch.setattr("src.generated_images.GENERATED_IMAGE_DIR", tmp_path)
    backend = _FakeBackend()
    service = ImageGenService(backend=backend, session_factory=session_factory)

    # Real album so the GalleryImage FK (foreign_keys=ON) is satisfiable.
    album_id = ensure_album("alice", "Atelier — Karlach", session_factory=session_factory)
    out = _run(service.generate("a fierce tiefling", "blurry", owner="alice", album_id=album_id))
    assert len(out) == 1
    rec = out[0]
    assert rec["seed"] == 123
    assert rec["url"].startswith("/api/generated-image/")
    # File written to disk.
    written = list(tmp_path.iterdir())
    assert len(written) == 1 and written[0].read_bytes() == PNG
    # Backend received the compiled prompt.
    assert backend.seen.prompt == "a fierce tiefling"
    assert backend.seen.negative_prompt == "blurry"

    # Gallery row persisted, owner/album-scoped.
    db = session_factory()
    try:
        row = db.query(GalleryImage).filter_by(owner="alice").one()
        assert row.filename == rec["filename"]
        assert row.album_id == album_id
        assert row.prompt == "a fierce tiefling"
        assert row.size == "1024x1024"
    finally:
        db.close()


def test_generate_requires_prompt(settings, session_factory):
    service = ImageGenService(backend=_FakeBackend(), session_factory=session_factory)
    with pytest.raises(ValueError):
        _run(service.generate("   ", owner="alice"))


def test_generate_requires_checkpoint(settings, session_factory):
    settings[svc_mod.SETTING_CHECKPOINT] = ""
    service = ImageGenService(backend=_FakeBackend(), session_factory=session_factory)
    with pytest.raises(RuntimeError, match="checkpoint"):
        _run(service.generate("hero", owner="alice"))


def test_ensure_album_find_or_create(session_factory):
    a = ensure_album("alice", "Atelier — Karlach", session_factory=session_factory)
    b = ensure_album("alice", "Atelier — Karlach", session_factory=session_factory)
    assert a and a == b          # same album reused, not duplicated
    assert ensure_album("alice", "  ", session_factory=session_factory) is None

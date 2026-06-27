"""ComfyUI backend: queue → poll history → fetch images, over a mocked transport."""

import asyncio

import httpx
import pytest

from services.imagegen.base import GenSpec
from services.imagegen.comfy import ComfyBackend

# A 1x1 PNG.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000154a24f5f0000000049454e44ae426082"
)


def _spec(**kw):
    base = dict(prompt="hero", checkpoint="sdxl.safetensors")
    base.update(kw)
    return GenSpec(**base)


def _backend(handler, **kw):
    factory = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    kw.setdefault("poll_interval", 0.01)
    kw.setdefault("max_wait", 5.0)
    return ComfyBackend("http://comfy:8188", client_factory=factory, **kw)


def _run(coro):
    return asyncio.run(coro)


def test_generate_happy_path():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "pid1", "node_errors": {}})
        if path == "/history/pid1":
            return httpx.Response(200, json={"pid1": {
                "status": {"status_str": "success", "completed": True},
                "outputs": {"save": {"images": [
                    {"filename": "odysseus_0001.png", "subfolder": "", "type": "output"},
                ]}},
            }})
        if path == "/view":
            return httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"})
        return httpx.Response(404)

    result = _run(_backend(handler).generate(_spec(seed=7)))
    assert result.seed == 7
    assert result.backend == "comfy"
    assert result.model == "sdxl.safetensors"
    assert len(result.images) == 1
    assert result.images[0].data == PNG
    assert result.images[0].ext == "png"


def test_node_errors_raise():
    def handler(request):
        return httpx.Response(200, json={"prompt_id": "x", "node_errors": {"3": "bad ckpt"}})
    with pytest.raises(RuntimeError, match="errors"):
        _run(_backend(handler).generate(_spec()))


def test_execution_error_status_raises():
    def handler(request):
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "pid1"})
        return httpx.Response(200, json={"pid1": {
            "status": {"status_str": "error", "messages": [
                ["execution_error", {"exception_message": "OOM on the 4060"}],
            ]},
            "outputs": {},
        }})
    with pytest.raises(RuntimeError, match="OOM"):
        _run(_backend(handler).generate(_spec()))


def test_timeout_when_history_never_ready():
    def handler(request):
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "pid1"})
        return httpx.Response(200, json={})  # never appears
    with pytest.raises(TimeoutError):
        _run(_backend(handler, max_wait=0.05).generate(_spec()))


def test_health_ok_and_bad():
    ok = _run(_backend(lambda r: httpx.Response(200, json={})).health())
    assert ok == (True, "")
    bad_ok, reason = _run(_backend(lambda r: httpx.Response(500)).health())
    assert bad_ok is False and "500" in reason

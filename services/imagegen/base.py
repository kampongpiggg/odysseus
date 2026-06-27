"""
services/imagegen/base.py

The backend-agnostic contract for image serving: a :class:`GenSpec` (what to
render), a :class:`GenResult` (the raw image bytes a backend produced), and the
:class:`ImageBackend` interface every backend implements. Keeping this free of
any HTTP/Comfy specifics lets the service select between backends and lets tests
swap in a fake.
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

# A reasonable SDXL ceiling on an 8GB card; the service clamps requests to it.
MAX_DIMENSION = 1536
SEED_MAX = 2**32 - 1


@dataclass
class LoraSpec:
    """A LoRA to stack on the base checkpoint."""
    name: str                       # filename as ComfyUI lists it (e.g. "dndpainterly.safetensors")
    weight: float = 0.8             # applied to both model and clip strength


@dataclass
class GenSpec:
    """Everything needed to render one image, backend-independent."""
    prompt: str
    negative_prompt: str = ""
    width: int = 1024
    height: int = 1024
    steps: int = 28
    cfg: float = 6.0
    sampler: str = "dpmpp_2m"
    scheduler: str = "karras"
    seed: int = -1                  # -1 → randomized at dispatch
    checkpoint: str = ""            # base SDXL checkpoint filename (backend-specific)
    loras: List[LoraSpec] = field(default_factory=list)
    batch_size: int = 1

    def resolved_seed(self) -> int:
        """Concrete seed, randomizing when unset so results are reproducible
        once recorded."""
        return self.seed if self.seed is not None and self.seed >= 0 else random.randint(0, SEED_MAX)


@dataclass
class GenImage:
    data: bytes                     # raw image bytes (PNG)
    ext: str = "png"


@dataclass
class GenResult:
    images: List[GenImage] = field(default_factory=list)
    seed: int = 0                   # the concrete seed used
    model: str = ""                 # checkpoint actually used (for gallery metadata)
    backend: str = ""


class ImageBackend(ABC):
    """A renderer that turns a :class:`GenSpec` into image bytes."""

    name: str = "base"

    @abstractmethod
    async def generate(self, spec: GenSpec) -> GenResult:
        """Render ``spec`` and return the produced image(s). Raises on failure."""
        raise NotImplementedError

    @abstractmethod
    async def health(self) -> Tuple[bool, str]:
        """Cheap reachability/readiness probe → ``(ok, reason)``."""
        raise NotImplementedError

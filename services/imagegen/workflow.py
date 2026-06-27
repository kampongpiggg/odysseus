"""
services/imagegen/workflow.py

Build a ComfyUI **API-format** prompt graph for SDXL txt2img, with optional LoRA
stacking. Pure function (no I/O) so the graph shape is unit-testable independent
of a running ComfyUI.

The graph is the node dict ComfyUI's ``POST /prompt`` expects: string node ids →
``{"class_type", "inputs"}``, where an input wired from another node is
``[node_id, output_index]``. LoRAs are chained model→model / clip→clip so the
KSampler and text encoders consume the last LoRA in the stack (or the checkpoint
directly when there are none).
"""

from __future__ import annotations

from typing import Any, Dict

from services.imagegen.base import GenSpec

# Stable node ids (the SaveImage node is referenced by the backend to find outputs).
NODE_CHECKPOINT = "ckpt"
NODE_POS = "pos"
NODE_NEG = "neg"
NODE_LATENT = "latent"
NODE_SAMPLER = "sampler"
NODE_DECODE = "decode"
NODE_SAVE = "save"

SAVE_PREFIX = "odysseus"


def build_sdxl_workflow(spec: GenSpec, seed: int) -> Dict[str, Any]:
    """Return the ComfyUI API graph for ``spec`` using the concrete ``seed``.

    ``spec.checkpoint`` must name a checkpoint ComfyUI can load; ``spec.loras``
    (if any) are stacked in order on top of it.
    """
    if not spec.checkpoint:
        raise ValueError("A base checkpoint is required to build the workflow.")

    graph: Dict[str, Any] = {
        NODE_CHECKPOINT: {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": spec.checkpoint},
        },
    }

    # Start model/clip at the checkpoint, then thread each LoRA through.
    model_src: list = [NODE_CHECKPOINT, 0]
    clip_src: list = [NODE_CHECKPOINT, 1]
    for i, lora in enumerate(spec.loras):
        node_id = f"lora{i}"
        graph[node_id] = {
            "class_type": "LoraLoader",
            "inputs": {
                "lora_name": lora.name,
                "strength_model": float(lora.weight),
                "strength_clip": float(lora.weight),
                "model": model_src,
                "clip": clip_src,
            },
        }
        model_src = [node_id, 0]
        clip_src = [node_id, 1]

    graph[NODE_POS] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": spec.prompt, "clip": clip_src},
    }
    graph[NODE_NEG] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": spec.negative_prompt, "clip": clip_src},
    }
    graph[NODE_LATENT] = {
        "class_type": "EmptyLatentImage",
        "inputs": {
            "width": int(spec.width),
            "height": int(spec.height),
            "batch_size": max(1, int(spec.batch_size)),
        },
    }
    graph[NODE_SAMPLER] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": int(seed),
            "steps": int(spec.steps),
            "cfg": float(spec.cfg),
            "sampler_name": spec.sampler,
            "scheduler": spec.scheduler,
            "denoise": 1.0,
            "model": model_src,
            "positive": [NODE_POS, 0],
            "negative": [NODE_NEG, 0],
            "latent_image": [NODE_LATENT, 0],
        },
    }
    graph[NODE_DECODE] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": [NODE_SAMPLER, 0], "vae": [NODE_CHECKPOINT, 2]},
    }
    graph[NODE_SAVE] = {
        "class_type": "SaveImage",
        "inputs": {"images": [NODE_DECODE, 0], "filename_prefix": SAVE_PREFIX},
    }
    return graph

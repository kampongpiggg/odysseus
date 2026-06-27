"""SDXL ComfyUI workflow builder: graph shape, wiring, and LoRA stacking."""

import pytest

from services.imagegen.base import GenSpec, LoraSpec
from services.imagegen.workflow import (
    NODE_CHECKPOINT, NODE_DECODE, NODE_LATENT, NODE_NEG, NODE_POS,
    NODE_SAMPLER, NODE_SAVE, build_sdxl_workflow,
)


def _spec(**kw):
    base = dict(prompt="a hero", negative_prompt="blurry", checkpoint="sdxl.safetensors",
                width=1024, height=768, steps=30, cfg=6.5, sampler="euler", scheduler="normal")
    base.update(kw)
    return GenSpec(**base)


def test_requires_checkpoint():
    with pytest.raises(ValueError):
        build_sdxl_workflow(_spec(checkpoint=""), seed=1)


def test_core_nodes_present_and_wired():
    g = build_sdxl_workflow(_spec(), seed=42)
    for node in (NODE_CHECKPOINT, NODE_POS, NODE_NEG, NODE_LATENT, NODE_SAMPLER, NODE_DECODE, NODE_SAVE):
        assert node in g
    assert g[NODE_CHECKPOINT]["inputs"]["ckpt_name"] == "sdxl.safetensors"
    s = g[NODE_SAMPLER]["inputs"]
    assert s["seed"] == 42 and s["steps"] == 30 and s["cfg"] == 6.5
    assert s["sampler_name"] == "euler" and s["scheduler"] == "normal"
    # KSampler consumes the text encoders and latent.
    assert s["positive"] == [NODE_POS, 0]
    assert s["negative"] == [NODE_NEG, 0]
    assert s["latent_image"] == [NODE_LATENT, 0]
    # No LoRA → text encoders + sampler read the checkpoint directly.
    assert g[NODE_POS]["inputs"]["clip"] == [NODE_CHECKPOINT, 1]
    assert s["model"] == [NODE_CHECKPOINT, 0]
    assert g[NODE_LATENT]["inputs"] == {"width": 1024, "height": 768, "batch_size": 1}


def test_prompt_text_threaded():
    g = build_sdxl_workflow(_spec(), seed=1)
    assert g[NODE_POS]["inputs"]["text"] == "a hero"
    assert g[NODE_NEG]["inputs"]["text"] == "blurry"


def test_single_lora_chained_between_checkpoint_and_consumers():
    g = build_sdxl_workflow(_spec(loras=[LoraSpec(name="style.safetensors", weight=0.7)]), seed=1)
    assert "lora0" in g
    lora = g["lora0"]["inputs"]
    assert lora["lora_name"] == "style.safetensors"
    assert lora["strength_model"] == 0.7 and lora["strength_clip"] == 0.7
    assert lora["model"] == [NODE_CHECKPOINT, 0]
    assert lora["clip"] == [NODE_CHECKPOINT, 1]
    # Consumers now read the LoRA outputs, not the checkpoint.
    assert g[NODE_SAMPLER]["inputs"]["model"] == ["lora0", 0]
    assert g[NODE_POS]["inputs"]["clip"] == ["lora0", 1]


def test_multiple_loras_stack_in_order():
    g = build_sdxl_workflow(_spec(loras=[
        LoraSpec(name="a", weight=0.8), LoraSpec(name="b", weight=0.5),
    ]), seed=1)
    # Second LoRA chains off the first.
    assert g["lora1"]["inputs"]["model"] == ["lora0", 0]
    assert g["lora1"]["inputs"]["clip"] == ["lora0", 1]
    # Sampler reads the last LoRA in the stack.
    assert g[NODE_SAMPLER]["inputs"]["model"] == ["lora1", 0]


def test_resolved_seed_randomizes_when_unset():
    spec = _spec(seed=-1)
    s1, s2 = spec.resolved_seed(), spec.resolved_seed()
    assert 0 <= s1 <= 2**32 - 1
    # Fixed seed passes through.
    assert _spec(seed=99).resolved_seed() == 99

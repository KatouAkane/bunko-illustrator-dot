"""1024 px paired pose/depth controls. These are guides, never final art overlays."""
from __future__ import annotations

import colorsys
import copy
import math

import numpy as np
from PIL import Image, ImageDraw

SIZE = 1024
PHALANGES = (1., .65, .45)
RADII = (11., 9.5, 8., 5.8)
POSE_END, DEPTH_END = .56, .60
DEPTH_STRENGTH = .54

# Coordinates in the contact crop. Each row = MCP, proximal length and
# three absolute segment bearings. Right thumb exists but is behind the grip.
_POSES = {
    "shutter": ((210, 526), (
        ((259, 377), 60, (-64, -29, -5)),
        ((273, 316), 67, (-14, -3, 12)),
        ((286, 389), 69, (-8, 9, 37)),
        ((285, 413), 65, (-7, 11, 39)),
        ((278, 451), 53, (0, 17, 41)),
    )),
    "palm_up": ((829, 737), (
        ((752, 578), 66, (-99, -111, -133)),
        ((696, 596), 65, (170, 190, 214)),
        ((681, 629), 72, (171, 188, 214)),
        ((677, 650), 68, (171, 188, 214)),
        ((675, 683), 54, (170, 193, 218)),
    )),
}


def landmarks(pose: str) -> np.ndarray:
    """Wrist and five MCP→PIP→DIP→TIP chains, in OpenPose hand order."""
    if pose not in _POSES:
        raise ValueError("Choose shutter or palm_up")
    wrist, chains = _POSES[pose]
    points = [wrist]
    for (x, y), length, angles in chains:
        points.append((x, y))
        for ratio, angle in zip(PHALANGES, angles):
            theta = math.radians(angle)
            x += length * ratio * math.cos(theta)
            y += length * ratio * math.sin(theta)
            points.append((x, y))
    return np.asarray(points, dtype=np.float32)


def _frustum(depth, a, b, ra, rb, z):
    """Analytic orthographic upper envelope of a linear family of balls.

    Maximize (ra+t*dr)^2 - |pixel-a-t*(b-a)|^2 over the closed segment.
    Clipping the maximizer gives hemispherical endcaps with a tapered shaft.
    """
    x0, y0 = np.floor(np.minimum(a, b) - max(ra, rb)).astype(int).clip(0, SIZE)
    x1, y1 = np.ceil(np.maximum(a, b) + max(ra, rb) + 1).astype(int).clip(0, SIZE)
    yy, xx = np.ogrid[y0:y1, x0:x1]
    x, y = xx - a[0], yy - a[1]
    dx, dy = b-a
    dr = rb-ra
    den = dx*dx + dy*dy - dr*dr
    if den <= 0:
        raise ValueError("Invalid taper: one cap contains the other")
    t = np.clip((x*dx + y*dy + ra*dr)/den, 0., 1.)
    q = (ra+t*dr)**2 - (x-t*dx)**2 - (y-t*dy)**2
    surface = np.where(q > 0, z + np.sqrt(np.maximum(q, 0)), 0)
    patch = depth[y0:y1, x0:x1]
    np.maximum(patch, surface, out=patch)


def _camera(depth):
    y, x = np.ogrid[:SIZE, :SIZE]
    body = (x >= 327) & (x <= 752) & (y >= 314) & (y <= 563)
    prism = (np.abs(x-546) < 89) & (y >= 232 + np.abs(x-546)*.76) & (y <= 337)
    depth[body] = 85
    depth[prism] = 113
    depth[296:315, 373:420] = 124  # shutter cap
    depth[344:551, 326:416] = 136  # leather grip
    radius = np.hypot(x-550, y-480)
    for r, level in ((152, 127), (141, 145), (119, 156), (105, 150)):
        depth[radius <= r] = level


def build_dual_rail(pose: str = "both") -> tuple[Image.Image, Image.Image]:
    """Return registered RGB pose and grayscale depth, with no metadata or source art."""
    skeleton = Image.new("RGB", (SIZE, SIZE))
    draw = ImageDraw.Draw(skeleton)
    depth = np.zeros((SIZE, SIZE), dtype=np.float32)
    _camera(depth)
    for side in (_POSES if pose == "both" else (pose,)):
        points = landmarks(side)
        for finger in range(5):
            if side == "shutter" and finger == 0:
                continue  # never draw a phantom thumb on the camera top
            first = 1 + 4*finger
            chain = [0, first, first+1, first+2, first+3]
            for j, (u, v) in enumerate(zip(chain, chain[1:])):
                a, b = points[u], points[v]
                color = colorsys.hsv_to_rgb((finger*4+j)/20, .96, 1.)
                draw.line([tuple(a.tolist()), tuple(b.tolist())],
                          fill=tuple(round(255*c) for c in color), width=3 if j < 3 else 2)
                if j == 0:
                    _frustum(depth, a, b, 32., RADII[0]+1, 170.)
                else:
                    _frustum(depth, a, b, RADII[j-1], RADII[j], 172.)
    return skeleton, Image.fromarray(np.rint(depth).clip(0, 255).astype(np.uint8))


def mean_masked_diff(before, after, mask) -> float:
    pre, out = np.asarray(before), np.asarray(after)
    area = np.asarray(mask)
    if pre.shape != out.shape or pre.ndim != 3 or pre.shape[-1] != 3 or area.shape != pre.shape[:2]:
        raise ValueError("Expected registered RGB crops and a single-channel mask")
    inside = area > (.5 if area.max(initial=0) <= 1 else 128)
    if not inside.any():
        raise ValueError("Empty denoise mask")
    return float(np.abs(out[inside].astype(float) - pre[inside].astype(float)).mean())


def assert_denoised(before, after, mask) -> float:
    delta = mean_masked_diff(before, after, mask)
    # An explicit exception remains active under python -O.
    if not math.isfinite(delta) or not delta > 10.0:
        raise AssertionError(f"mean_masked_diff must be > 10.0, got {delta:.3f}")
    return delta


def hand_graph(graph, *, source: str, mask: str, pose: str, depth: str,
               depth_model: str, seed: int) -> dict:
    """Feed one unmodified full-resolution crop through two early controls only."""
    from .prompt_compiler import compile_local_hand_slr_prompts
    from .recipe_compiler import validate_rx9070xt_guardrails
    from .schema import GuardrailBlockError
    if any(not s or any(c in s for c in ("/", "\\", ":", "\x00")) or s in (".", "..")
           for s in (source, mask, pose, depth, depth_model)):
        raise ValueError("Use local Comfy input and model basenames")
    result = copy.deepcopy(graph)
    kinds = {n["class_type"] for n in result.values()}
    if not {"ModelSamplingDiscrete", "IPAdapterAdvanced"} <= kinds:
        raise ValueError("Use a locked NoobAI V-Pred reference graph")
    discrete, = (n["inputs"] for n in result.values() if n["class_type"] == "ModelSamplingDiscrete")
    if (discrete.get("sampling") != "v_prediction" or discrete.get("zsnr") is not True
            or "AttentionCouplePPM" in kinds):
        raise ValueError("Use a single-character V-Pred ZSNR base for the hand crop")
    sampler, = (n["inputs"] for n in result.values() if n["class_type"] == "KSampler")
    decoder, = (n["inputs"] for n in result.values() if n["class_type"] == "VAEDecodeTiled")
    def add(key, kind, **inputs):
        if key in result:
            raise ValueError(f"Duplicate node: {key}")
        result[key] = {"class_type": kind, "inputs": inputs}
        return [key, 0]
    # Replace global portrait/wardrobe conditioning; do not paint another face in the crop.
    prompt = compile_local_hand_slr_prompts()
    clip = next(n["inputs"]["clip"] for n in result.values() if n["class_type"] == "CLIPTextEncode")
    sampler["positive"] = add("hand_pos", "CLIPTextEncode", clip=clip, text=prompt["noobai_local_pos"])
    sampler["negative"] = add("hand_neg", "CLIPTextEncode", clip=clip, text=prompt["noobai_local_neg"])
    decoder_id, = (key for key, node in result.items() if node["class_type"] == "VAEDecodeTiled")
    for node in result.values():
        if node["class_type"] == "SaveImage":
            node["inputs"]["images"] = [decoder_id, 0]  # never upscale a masked QC crop
    crop = add("crop", "LoadImage", image=source)
    region = add("region", "LoadImageMask", image=mask, channel="red")
    encoded = add("encoded", "VAEEncode", vae=decoder["vae"], pixels=crop)
    latent = add("masked", "SetLatentNoiseMask", samples=encoded, mask=region)
    sampler.update(latent_image=latent, denoise=.76, seed=seed)
    for tag, image, model, strength, end in (
        ("pose", pose, "noob_sdxl_controlnet_openpose.safetensors", .7, POSE_END),
        ("depth", depth, depth_model, DEPTH_STRENGTH, DEPTH_END),
    ):
        guide = add(tag, "LoadImage", image=image)
        cn = add(tag+"_model", "ControlNetLoader", control_net_name=model)
        key = tag+"_control"
        add(key, "ControlNetApplyAdvanced", positive=sampler["positive"],
            negative=sampler["negative"], control_net=cn, image=guide,
            strength=strength, start_percent=0., end_percent=end)
        sampler.update(positive=[key, 0], negative=[key, 1])
    checks = validate_rx9070xt_guardrails(result, arch="noobai")
    if any(d.severity == "BLOCK" for d in checks):
        raise GuardrailBlockError(checks)
    return result


def render_candidates(render, graph, before, mask_pixels, *, seed: int, **guides):
    """Run four independent seeds serially. The caller selects by visual review."""
    if np.asarray(before).shape != (SIZE, SIZE, 3):
        raise ValueError("Crop must be 1024 x 1024 RGB")
    mean_masked_diff(before, before, mask_pixels)  # reject empty/misaligned masks before any render
    candidates = []
    for offset in range(4):
        current = (seed + offset) % (2**32)
        rendered = render(hand_graph(graph, seed=current, **guides))
        delta = assert_denoised(before, rendered, mask_pixels)
        candidates.append((current, rendered, delta))
    return candidates

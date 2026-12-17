"""Compile a portable Bunko K1/K2 review recipe, never a native prompt or a job."""
from __future__ import annotations

import io
import json
import os
import re
import stat
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .prompt_compiler import check_redlines
from .schema import (
    BunkoCompilerError, KREA2_DEFAULT_CLIP, KREA2_DEFAULT_UNET, KREA2_DEFAULT_VAE,
    RX9070XT_LOCKED_VAE_OVERLAP, RX9070XT_LOCKED_VAE_TEMPORAL_OVERLAP,
    RX9070XT_LOCKED_VAE_TEMPORAL_SIZE, RX9070XT_LOCKED_VAE_TILE_SIZE,
)

BINDING = "bunko_k1k2_v1"
MAX_PNG_BYTES = 8 * 1024 * 1024
_SHOT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", re.ASCII)
_PNG = re.compile(r"([A-Za-z0-9][A-Za-z0-9_-]{0,79})\.png", re.ASCII | re.IGNORECASE)
_RESERVED = {"con", "prn", "aux", "nul"} | {
    f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10)
}
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_FLF_WEIGHTS = {
    "videoModelName": "wan2.1_flf2v_720p_14B_fp8_e4m3fn.safetensors",
    "videoTextEncoderName": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    "videoVaeName": "wan_2.1_vae.safetensors",
    "videoClipVisionName": "CLIP-ViT-H-14-laion2B-s32B-b79K.safetensors",
}


def _safe_name(name):
    m = _PNG.fullmatch(name) if isinstance(name, str) else None
    if m is None or m[1].lower() in _RESERVED:
        raise BunkoCompilerError("Use a portable PNG basename under the selected asset directory")
    return name


def _reparse(st):
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE)


def _read_pngs(directory, names, size):
    """Inspect local PNGs only, without export or mutation. Fail closed on detected aliasing."""
    root = Path(directory).absolute()
    for parent in (root, *root.parents):
        st = parent.lstat()
        if not stat.S_ISDIR(st.st_mode) or _reparse(st):
            raise BunkoCompilerError("Use a physical asset directory, not an alias")
    root_identity = root.lstat()
    with ExitStack() as stack:
        dir_fd = None
        if os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd and hasattr(os, "O_DIRECTORY"):
            dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
            stack.callback(os.close, dir_fd)
            if not os.path.samestat(os.fstat(dir_fd), root_identity):
                raise BunkoCompilerError("Asset directory changed during inspection")
        _validate_png_files(root, root_identity, dir_fd, names, size)


def _validate_png_files(root, root_identity, dir_fd, names, size):
    endpoint_pixels = []
    for index, name in enumerate(names):
        path = root / name
        lookup = lambda: path.lstat() if dir_fd is None else os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        before = lookup()
        if _reparse(before) or not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_PNG_BYTES:
            raise BunkoCompilerError(f"Not a bounded regular PNG: {name}")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        flags |= getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags) if dir_fd is None else os.open(name, flags, dir_fd=dir_fd)
        with os.fdopen(fd, "rb") as fh:
            opened = os.fstat(fh.fileno())
            if not os.path.samestat(before, opened) or not stat.S_ISREG(opened.st_mode):
                raise BunkoCompilerError(f"PNG changed during inspection: {name}")
            raw = fh.read(MAX_PNG_BYTES + 1)
            after = os.fstat(fh.fileno())
            current = lookup()
            if (len(raw) != opened.st_size or len(raw) > MAX_PNG_BYTES or
                    after.st_size != opened.st_size or after.st_mtime_ns != opened.st_mtime_ns or
                    not os.path.samestat(current, opened) or not os.path.samestat(root.lstat(), root_identity)
                    or _reparse(current)):
                raise BunkoCompilerError(f"PNG changed during inspection: {name}")
        try:
            with Image.open(io.BytesIO(raw), formats=("PNG",)) as image:
                if image.size != size or getattr(image, "n_frames", 1) != 1:
                    raise BunkoCompilerError(f"All input PNGs must be still {size[0]}×{size[1]}: {name}")
                image.verify()
            with Image.open(io.BytesIO(raw), formats=("PNG",)) as image:
                image.load()
                if index < 2:
                    endpoint_pixels.append(image.convert("RGB").tobytes())
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
            raise BunkoCompilerError(f"Invalid PNG: {name}") from exc
    if endpoint_pixels[0] == endpoint_pixels[1]:
        raise BunkoCompilerError("K1 and K2 must be independently drawn endpoints")


def _block(id_, kind, category, params, *, arch="krea2", inputs=None, next_id=None):
    out = dict(id=id_, kind=kind, category=category, arch=arch, params=params, inputs=inputs or {})
    if next_id is not None:
        out["nextId"] = next_id
    return out


def compile_dual_keyframe_recipe(
    *, asset_root, shot_id, k1, k2, depth=None, lineart=None, orientation="landscape",
    frame_count=33, fps=24, seed=849201442, motion_prompt="",
):
    """Produce a review-first Wan 2.1 FLF recipe referencing separately staged PNGs.

    Stage rails are review references, not ControlNet or additional samplers. The
    stock Wan FLF graph cannot accept those links without changing its safety contract.
    """
    if not isinstance(shot_id, str) or not _SHOT.fullmatch(shot_id):
        raise BunkoCompilerError("Invalid shot id")
    if (depth is None) != (lineart is None):
        raise BunkoCompilerError("Bind both depth and lineart rails, or neither")
    names = [_safe_name(k1), _safe_name(k2)] + ([_safe_name(depth), _safe_name(lineart)] if depth is not None else [])
    if len(names) not in (2, 4) or len({n.lower() for n in names}) != len(names):
        raise BunkoCompilerError("Use separate PNG names for each endpoint and rail")
    if orientation not in ("landscape", "portrait"):
        raise BunkoCompilerError("Use landscape or portrait orientation")
    width, height = (1280, 720) if orientation == "landscape" else (720, 1280)
    if type(frame_count) is not int or not 9 <= frame_count <= 65 or frame_count % 4 != 1:
        raise BunkoCompilerError("Wan FLF requires 9–65 frames of the form 4k+1")
    if type(fps) is not int or not 1 <= fps <= 60 or type(seed) is not int or not 0 <= seed < 2 ** 53:
        raise BunkoCompilerError("Invalid fps or seed")
    if (not isinstance(motion_prompt, str) or len(motion_prompt) > 2048 or
            any(c in "/\\:" or ord(c) < 32 or ord(c) == 127 or 0xd800 <= ord(c) <= 0xdfff for c in motion_prompt)):
        raise BunkoCompilerError("Use a single plain-text motion description, not paths or URLs")
    check_redlines("krea2", shot_id, motion_prompt, *names)
    _read_pngs(asset_root, names, (width, height))
    motion = dict(
        engineMode="wan_i2v", frameBinding="first_last", keyframeSource=BINDING,
        sourceImagePath=k1, endImagePath=k2, width=width, height=height,
        frameCount=frame_count, fps=fps, motionPrompt=motion_prompt, **_FLF_WEIGHTS,
    )
    if depth is not None:
        motion.update(stageDepthGuidePath=depth, stageLineartGuidePath=lineart)
    rows = [
        _block("hat_1", "hat_workflow_entry", "preset_hat", dict(tier="high_1080p",
               gateMode="review_first", seed=seed, presetId="break_dimension_cinema_lighting"), next_id="model_1"),
        _block("model_1", "model_krea2_loader", "model", dict(unetName=KREA2_DEFAULT_UNET,
               weightDtype="fp8_e4m3fn", clipName=KREA2_DEFAULT_CLIP, clipType="qwen_image",
               vaeName=KREA2_DEFAULT_VAE), next_id="prompt_pos_1"),
        _block("prompt_pos_1", "prompt_positive", "conditioning", dict(
               text="Keep approved keyframe composition and continuity", autoQualityPrefix=False), next_id="latent_1"),
        _block("latent_1", "latent_canvas_size", "sampler", dict(
               width=width, height=height, batchSize=1, followHardwareTier=False), next_id="sampler_1"),
        _block("sampler_1", "sampler_single_pass", "sampler", dict(
               steps=20, cfg=1.0, cfgExpertUnlocked=False, samplerName="euler", scheduler="simple",
               denoise=1.0, seed=seed), inputs=dict(
               model_in="model_1", positive_in="prompt_pos_1", latent_in="latent_1"), next_id="vae_1"),
        _block("vae_1", "vae_unified_codec", "vae", dict(mode="decode_tiled",
               tileSize=RX9070XT_LOCKED_VAE_TILE_SIZE, overlap=RX9070XT_LOCKED_VAE_OVERLAP,
               temporalSize=RX9070XT_LOCKED_VAE_TEMPORAL_SIZE, temporalOverlap=RX9070XT_LOCKED_VAE_TEMPORAL_OVERLAP,
               locked512x64=True), inputs=dict(vae_in="model_1", latent_in="sampler_1"), next_id="flf_1"),
        _block("flf_1", "video_motion_i2v", "image_io", motion, arch="universal",
               inputs=dict(image_in="vae_1"), next_id="output_1"),
        _block("output_1", "image_output_stage", "image_io", dict(
               filenamePrefix=f"Bunko_{shot_id}", autoPurgeAfterSave=True),
               arch="universal", inputs=dict(image_in="flf_1")),
    ]
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    title = f"Bunko K1 K2 · {shot_id}"
    identity = f"bunko_k1k2_{shot_id}"
    return dict(
        format="comfy-scratch-recipe", schemaVersion=1,
        metadata=dict(recipeId=identity, titleZh=title, summaryZh="Wan 2.1 首尾原画 · 仅审阅",
                      arch="krea2", recommendedTier="high_1080p", exportedAt=stamp, pluginVersion="0.4.0"),
        workspace=dict(schemaVersion=1, workspaceId=identity, title=title, gateMode="review_first",
                       rootHatId="hat_1", blocks={b["id"]: b for b in rows}, detachedRootIds=[], updatedAt=stamp),
        macros=[], dependencies=dict(requiredModelPacks=[], requiredCustomNodes=[], referencedLoras=[]),
    )


def write_dual_keyframe_recipe(output, **kwargs):
    out = Path(output)
    if not out.name.lower().endswith(".csrecipe.json"):
        raise BunkoCompilerError("Output filename must end in .csrecipe.json")
    recipe = compile_dual_keyframe_recipe(**kwargs)
    raw = (json.dumps(recipe, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
    with out.open("xb") as fh:
        fh.write(raw)

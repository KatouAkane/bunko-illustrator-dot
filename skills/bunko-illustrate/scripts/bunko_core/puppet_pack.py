"""Frozen character_puppet_pack v1: detached, bounded PNG snapshots."""
from __future__ import annotations

from io import BytesIO
import math
import re

import numpy as np
from PIL import Image

ROLES = {"eye_layers": ("open", "half", "closed"),
         "mouth_layers": ("closed", "half_a_e", "open_a_o")}
MAX_PIXELS = 1920 * 1080
MAX_RENDER_PNG = 8 * 1024 * 1024
ROLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", re.ASCII)
MAX_PNG = 24 * 1024 * 1024
SAFE_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", re.ASCII)
DEVICE = re.compile(r"(?i:con|prn|aux|nul|com[0-9]|lpt[0-9])")


def _reference(value):
    if not isinstance(value, str) or len(value) > 230 or not value.endswith(".png"):
        raise ValueError("Expected portable relative PNG reference")
    parts = value.split("/")
    if any(not SAFE_COMPONENT.fullmatch(p) or p.endswith(".") or
           DEVICE.fullmatch(p.split(".")[0]) for p in parts):
        raise ValueError("Invalid portable PNG component")
    return value


def _vector(value, length):
    if not isinstance(value, list) or len(value) != length or any(type(v) is not int for v in value):
        raise ValueError("Expected exact integer coordinates")
    return value


def _rect(box, width, height):
    x1, y1, x2, y2 = _vector(box, 4)
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError("Invalid bounded half-open ROI")
    return x1, y1, x2, y2


def validate_manifest(doc):
    fields = {"schema_version", "character_id", "canvas_size", "height_cm", "head_pivot_xy",
              "eye_roi", "mouth_roi", "body_base_rgba", *ROLES}
    if not isinstance(doc, dict) or doc.keys() != fields or doc["schema_version"] != "1.0":
        raise ValueError("Invalid puppet v1 envelope")
    role = doc["character_id"]
    if not isinstance(role, str) or not ROLE_ID.fullmatch(role):
        raise ValueError("Invalid character_id")
    h = doc["height_cm"]
    if type(h) not in (int, float) or not 5 <= h <= 400 or not math.isfinite(h):
        raise ValueError("Invalid height_cm")
    w, y = _vector(doc["canvas_size"], 2)
    if not (16 <= w <= 1920 and 16 <= y <= 1920 and w * y <= MAX_PIXELS):
        raise ValueError("Invalid canvas size")
    px, py = _vector(doc["head_pivot_xy"], 2)
    if not (0 <= px < w and 0 <= py < y):
        raise ValueError("Pivot outside character canvas")
    eye, mouth = _rect(doc["eye_roi"], w, y), _rect(doc["mouth_roi"], w, y)
    if min(eye[2], mouth[2]) > max(eye[0], mouth[0]) and min(eye[3], mouth[3]) > max(eye[1], mouth[1]):
        raise ValueError("Eye and mouth ROI must not overlap")
    paths = [_reference(doc["body_base_rgba"])]
    for key, states in ROLES.items():
        refs = doc[key]
        if not isinstance(refs, dict) or refs.keys() != set(states):
            raise ValueError(f"Invalid {key} state map")
        paths.extend(_reference(refs[state]) for state in states)
    if len({name.lower() for name in paths}) != len(paths):
        raise ValueError("Puppet role paths must be distinct on case-insensitive filesystems")
    return doc


def _decode(png, sizes):
    if not isinstance(png, bytes) or not 0 < len(png) <= MAX_PNG or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Expected bounded PNG snapshot")
    try:
        with Image.open(BytesIO(png), formats=("PNG",)) as im:
            if im.size not in sizes or im.mode != "RGBA" or getattr(im, "n_frames", 1) != 1:
                raise ValueError("Expected single straight RGBA image with exactly the declared bounds")
            if im.info.get("icc_profile") or (im.info.get("gamma") is not None and "srgb" not in im.info):
                raise ValueError("Convert input to sRGB before compiling a puppet")
            return np.array(im)
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Unreadable PNG") from exc


def _encode(a):
    a[a[..., 3] <= 2, :3] = 0
    out = BytesIO()
    Image.fromarray(a).save(out, format="PNG", compress_level=6)
    encoded = out.getvalue()
    if len(encoded) > MAX_RENDER_PNG:
        raise ValueError("Puppet layer exceeds the compositor's PNG budget")
    return encoded


def compile_assets(doc, assets):
    """Validate declared snapshots and return normalized bytes at the same refs.

    Full-canvas differences must have alpha <=2 outside their ROI, and are
    canonicalized to ROI-size. All 3x3 states then share exact integer anchors.
    """
    validate_manifest(doc)
    w, h = doc["canvas_size"]
    body = doc["body_base_rgba"]
    refs = {body, *(name for key in ROLES for name in doc[key].values())}
    if not isinstance(assets, dict) or assets.keys() != refs:
        raise ValueError("Expected exactly the seven declared PNG snapshots")
    outputs = {body: _encode(_decode(assets[body], {(w, h)}))}
    for key, states in ROLES.items():
        x1, y1, x2, y2 = doc["eye_roi" if key == "eye_layers" else "mouth_roi"]
        size = (x2 - x1, y2 - y1)
        for state in states:
            ref = doc[key][state]
            image = _decode(assets[ref], {(w, h), size})
            if image.shape[:2] == (h, w):
                alpha = image[..., 3]
                if any(np.any(region > 2) for region in
                       (alpha[:y1], alpha[y2:], alpha[y1:y2, :x1], alpha[y1:y2, x2:])):
                    raise ValueError(f"{key}:{state} leaks outside declared ROI")
                image = image[y1:y2, x1:x2].copy()
            outputs[ref] = _encode(image)
    return outputs

"""Offline cel-style v1 palette extraction and hard, non-dithered assignment."""
from __future__ import annotations

import math
import re

import numpy as np

_GROUPS = ("skin", "hair", "uniform")
_TONES = ("base_hex", "shadow_1_hex", "highlight_hex")
_KEYS = {"schema_version", "profile_id", "paper_grain", "wet_rim", "swatches",
         "iro_toresu_line_hex", "line_width_px", "max_quantized_delta_e2000"}
_HEX = re.compile(r"#[0-9A-Fa-f]{6}")


def rgb_lab(rgb):
    """8-bit sRGB -> CIELAB, D65 2° white."""
    x = np.asarray(rgb, dtype=np.float64) / 255
    x = np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)
    xyz = (x @ np.array([[.4124564, .2126729, .0193339],
                         [.3575761, .7151522, .1191920],
                         [.1804375, .0721750, .9503041]])) / [.95047, 1, 1.08883]
    d = 6 / 29
    f = np.where(xyz > d ** 3, np.cbrt(xyz), xyz / (3 * d ** 2) + 4 / 29)
    return np.stack((116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]),
                     200 * (f[..., 1] - f[..., 2])), axis=-1)


def delta_e2000(x, y):
    """Unit parametric weights; Sharma, Wu & Dalal (2005), doi:10.1002/col.20070."""
    l1, a1, b1 = np.moveaxis(np.asarray(x, dtype=float), -1, 0)
    l2, a2, b2 = np.moveaxis(np.asarray(y, dtype=float), -1, 0)
    c = (np.hypot(a1, b1) + np.hypot(a2, b2)) / 2
    g = .5 * (1 - np.sqrt(c ** 7 / (c ** 7 + 25 ** 7)))
    a1, a2 = a1 * (1 + g), a2 * (1 + g)
    c1, c2 = np.hypot(a1, b1), np.hypot(a2, b2)
    h1, h2 = np.degrees(np.arctan2(b1, a1)) % 360, np.degrees(np.arctan2(b2, a2)) % 360
    h1, h2 = np.where(c1 == 0, 0, h1), np.where(c2 == 0, 0, h2)
    zero = (c1 * c2) == 0
    h_diff = h2 - h1
    dh = np.where(zero, 0, np.where(h_diff > 180, h_diff - 360,
                                   np.where(h_diff < -180, h_diff + 360, h_diff)))
    h_sum = h1 + h2
    h = np.where(zero, h_sum, np.where(np.abs(h_diff) <= 180, h_sum / 2,
                                      np.where(h_sum < 360, (h_sum + 360) / 2, (h_sum - 360) / 2)))
    c = (c1 + c2) / 2
    l = (l1 + l2) / 2
    cos = lambda a: np.cos(np.radians(a))
    t = 1 - .17 * cos(h - 30) + .24 * cos(2 * h) + .32 * cos(3 * h + 6) - .20 * cos(4 * h - 63)
    sl = 1 + .015 * (l - 50) ** 2 / np.sqrt(20 + (l - 50) ** 2)
    sc, sh = 1 + .045 * c, 1 + .015 * c * t
    rt = -2 * np.sqrt(c ** 7 / (c ** 7 + 25 ** 7)) * np.sin(np.radians(60 * np.exp(-((h - 275) / 25) ** 2)))
    dl, dc = (l2 - l1) / sl, (c2 - c1) / sc
    d_h = 2 * np.sqrt(c1 * c2) * np.sin(np.radians(dh / 2)) / sh
    return np.sqrt(np.maximum(0, dl * dl + dc * dc + d_h * d_h + rt * dc * d_h))


def _rgb(value):
    if not isinstance(value, str) or not _HEX.fullmatch(value):
        raise ValueError("Expected #RRGGBB color")
    return [int(value[i:i+2], 16) for i in (1, 3, 5)]


def _hex(rgb):
    return "#" + "".join(f"{int(v):02X}" for v in rgb)


def validate_profile(profile):
    if not isinstance(profile, dict) or profile.keys() != _KEYS or profile["schema_version"] != "1.0":
        raise ValueError("Invalid cel style v1 envelope")
    if profile["paper_grain"] is not False or profile["wet_rim"] is not False:
        raise ValueError("Cel style prohibits paper grain and wet rim")
    if not isinstance(profile["profile_id"], str) or not profile["profile_id"].strip() or len(profile["profile_id"]) > 128:
        raise ValueError("Invalid profile_id")
    for key, limit in (("line_width_px", 64), ("max_quantized_delta_e2000", 3.5)):
        value = profile[key]
        if type(value) not in (float, int) or not 0 < value <= limit or not math.isfinite(value):
            raise ValueError(f"Invalid {key}")
    swatches = profile["swatches"]
    if not isinstance(swatches, dict) or swatches.keys() != set(_GROUPS):
        raise ValueError("Invalid swatch groups")
    for swatch in swatches.values():
        if not isinstance(swatch, dict) or swatch.keys() != set(_TONES):
            raise ValueError("Invalid swatch tones")
        for v in swatch.values():
            _rgb(v)
    _rgb(profile["iro_toresu_line_hex"])
    return profile


def _center(samples):
    """Choose the observed RGB nearest the per-channel median; ties are stable."""
    colors, counts = np.unique(samples, axis=0, return_counts=True)
    med = rgb_lab(np.median(samples, axis=0))
    return colors[np.lexsort((-counts, delta_e2000(rgb_lab(colors), med)))[0]]


def analyze_profile(rgba, regions, profile_id, line_width_px=1.5):
    """Extract from RGB samples in author-labeled ROIs; never guess skin/hair identity."""
    if not isinstance(regions, dict) or regions.keys() != {*_GROUPS, "line"}:
        raise ValueError("Expected skin, hair, uniform and line ROIs")
    height, width = rgba.shape[:2]

    def samples(key):
        box = regions[key]
        if not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box):
            raise ValueError(f"Invalid {key} ROI")
        x, y, x2, y2 = box
        if not (0 <= x < x2 <= width and 0 <= y < y2 <= height):
            raise ValueError(f"{key} ROI outside reference")
        crop = rgba[y:y2, x:x2]
        rgb = crop[crop[..., 3] > 2, :3]
        if len(rgb) < 3:
            raise ValueError(f"{key} ROI needs at least three visible pixels")
        return rgb

    swatches = {}
    for key in _GROUPS:
        rgb = samples(key)
        # Stable split into luminance bands, with observed colors, not invented RGB.
        ordered = rgb[np.argsort(rgb_lab(rgb)[..., 0], kind="stable")]
        lower, middle, upper = np.array_split(ordered, 3)
        swatches[key] = dict(zip(_TONES, (_hex(_center(x)) for x in (middle, lower, upper))))
    profile = dict(schema_version="1.0", profile_id=profile_id,
                                 paper_grain=False, wet_rim=False, swatches=swatches,
                                 iro_toresu_line_hex=_hex(_center(samples("line"))),
                                 line_width_px=line_width_px, max_quantized_delta_e2000=3.5)
    # Advertise the cap only after proving it on the reference, including outside the ROIs.
    quantize(rgba, profile)
    return profile


def quantize(rgba, profile):
    """Hard nearest tone, no RGB dithering; fail closed on visible out-of-gamut pixels."""
    validate_profile(profile)
    out = rgba.copy()
    mask = rgba[..., 3] > 2
    out[~mask, :3] = 0
    palette = np.array([_rgb(profile["swatches"][group][tone])
                        for group in _GROUPS for tone in _TONES] +
                       [_rgb(profile["iro_toresu_line_hex"])], dtype=np.uint8)
    plab = rgb_lab(palette)
    rgb = rgba[mask, :3]
    target = np.empty_like(rgb)
    maximum = 0.
    for start in range(0, len(rgb), 32_768):
        chunk = rgb[start:start + 32_768]
        distances = delta_e2000(rgb_lab(chunk)[:, None, :], plab[None, :, :])
        idx = distances.argmin(axis=1)
        maximum = max(maximum, float(distances[np.arange(len(chunk)), idx].max()))
        target[start:start + len(chunk)] = palette[idx]
    if maximum > profile["max_quantized_delta_e2000"]:
        raise ValueError(f"Palette error {maximum:.4f} ΔE00 exceeds profile cap")
    out[mask, :3] = target
    return out, maximum

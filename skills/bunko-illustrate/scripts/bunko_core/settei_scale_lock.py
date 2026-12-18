"""Deterministic settei geometry for static Bunko storyboard drafts.

The proposed calibration is editor input, not a change to puppet Wire B. Use
measured landmarks tied to the authored raster, never guessed from transparency.
Projection uses fronto-parallel standees at declared normalized stage distances.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import re

from .puppet_pack import validate_manifest

FRAMINGS = ("ECU", "CU", "MS", "FS", "WS")
# Height at 180 cm and nominal distance, in screen-height permille.
_DENSITY = dict(zip(FRAMINGS, (1900, 1450, 1120, 760, 420), strict=True))
_POINTS = ("crown", "shoulder", "feet")
_SHA = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Settei:
    size: tuple[int, int]
    height_cm: Fraction
    pivot: tuple[int, int]
    eye_xy: tuple[Fraction, Fraction]
    points: tuple[tuple[int, int], ...]
    body_sha256: str
    visual_bundle_sha256: str


def _ij(value, size):
    if (type(value) is not list or len(value) != 2
            or any(type(x) is not int or not 0 <= x < cap for x, cap in zip(value, size, strict=True))):
        raise ValueError("Settei landmark must be on the declared raster")
    return tuple(value)


def read_settei(role, record):
    """Validate an explicit sidecar calibration without opening any image paths."""
    if type(record) is not dict or record.keys() != {"puppet", "landmarks", "body_sha256", "visual_bundle_sha256"}:
        raise ValueError("Expected puppet, landmarks, body digest and declared visual bundle digest")
    doc = validate_manifest(record["puppet"])
    if doc["character_id"] != role:
        raise ValueError("Settei role differs from puppet character_id")
    digest = record["body_sha256"]
    if type(digest) is not str or _SHA.fullmatch(digest) is None:
        raise ValueError("Settei body_sha256 must be an exact lowercase SHA-256")
    bundle = record["visual_bundle_sha256"]
    if type(bundle) is not str or _SHA.fullmatch(bundle) is None or bundle == digest:
        raise ValueError("Declare a whole visual bundle SHA-256, not the body-only digest")
    marks = record["landmarks"]
    if type(marks) is not dict or marks.keys() != set(_POINTS):
        raise ValueError("Calibrate crown, shoulder and feet explicitly")
    size = tuple(doc["canvas_size"])
    points = tuple(_ij(marks[k], size) for k in _POINTS)
    eye = doc["eye_roi"]
    eye_xy = (Fraction(eye[0] + eye[2], 2), Fraction(eye[1] + eye[3], 2))
    if not points[0][1] <= eye_xy[1] < points[1][1] < points[2][1]:
        raise ValueError("Settei must order crown, eyes, shoulder and feet")
    return Settei(size, Fraction(str(doc["height_cm"])), tuple(doc["head_pivot_xy"]), eye_xy, points, digest, bundle)


def lock_anchors(cast, framing, size, roster, depths=None):
    """Produce one common camera/ground transform and bounded screen landmarks."""
    if framing not in FRAMINGS:
        raise ValueError("Unknown framing")
    if (type(size) not in (tuple, list) or len(size) != 2
            or any(type(x) is not int or x % 2 or not 16 <= x <= 1920 for x in size)
            or size[0] * size[1] > 1920 * 1080):
        raise ValueError("Settei needs a supported even output raster")
    if (type(cast) not in (tuple, list) or len(cast) > 3
            or any(type(role) is not str or role not in roster for role in cast) or len(set(cast)) != len(cast)):
        raise ValueError("Find 0–3 unique calibrated roles in the cast")
    if framing == "ECU" and len(cast) != 1:
        raise ValueError("Use ECU only for one calibrated character")
    if depths is None:
        depths = {role: 1000 for role in cast}
    if (type(depths) is not dict or depths.keys() != set(cast)
            or any(type(x) is not int or not 500 <= x <= 2000 for x in depths.values())):
        raise ValueError("Supply one normalized integer depth (500–2000) per visible role")
    if not cast:
        return {}
    w, h = size
    expected = {role: Fraction(_DENSITY[framing] * h, 180 * depths[role]) * roster[role].height_cm
                for role in cast}
    scale = {role: expected[role] / (roster[role].points[2][1] - roster[role].points[0][1])
             for role in cast}
    if framing in ("FS", "WS"):
        ground = Fraction(94 * h, 100)
    else:
        # Choose one camera height for the entire cast; never center actors independently.
        ref = max(cast, key=lambda role: (expected[role], role))
        ground = (Fraction(h * (46 if framing == "ECU" else 32), 100)
                  + scale[ref] * (roster[ref].points[2][1] - roster[ref].eye_xy[1]))
    shot = {}
    for slot, role in enumerate(cast, 1):
        data, k = roster[role], scale[role]
        feet_x, feet_y = data.points[2]
        foot_target = Fraction(w * slot, len(cast) + 1)

        def project(xy, k=k, foot_target=foot_target, feet_x=feet_x, feet_y=feet_y):
            return [round(foot_target + k * (xy[0] - feet_x)), round(ground + k * (xy[1] - feet_y))]

        anchors = {name: project(xy) for name, xy in zip(_POINTS, data.points, strict=True)}
        anchors["eyes"] = project(data.eye_xy)
        outside = [name for name, (x, y) in anchors.items() if not (0 <= x < w and 0 <= y < h)]
        intentional = {"crown", "shoulder", "feet"} if framing == "ECU" else (
            {"feet"} if framing in ("CU", "MS") else set())
        if set(outside) - intentional:
            raise ValueError(f"Settei drift would lose a required {framing} landmark for {role}")

        # Match Flow's cover fit and pivot convention at the neutral camera pose.
        sw, sh = data.size
        fit = max(Fraction(w, sw), Fraction(h, sh))
        relative = k / fit
        if not Fraction(1, 4) <= relative <= Fraction(5, 2):
            raise ValueError(f"Settei needs a different framing or calibrated raster for {role}")
        origin = (Fraction(w - sw * fit, 2), Fraction(h - sh * fit, 2))
        pivot = data.pivot
        offsets = (foot_target - k * feet_x - origin[0] - (fit - k) * pivot[0],
                   ground - k * feet_y - origin[1] - (fit - k) * pivot[1])
        if abs(offsets[0]) > w or abs(offsets[1]) > h:
            raise ValueError(f"Settei placement is outside the renderer's bounds for {role}")
        shot[role] = {
            "depth_permille": depths[role],
            "anchors_xy": anchors,
            "intentional_crop": outside,
            "projected_height_px": float(round(expected[role], 6)),
            "placement": {"scale": float(round(relative, 8)), "offset_xy": [float(round(x, 6)) for x in offsets],
                          "parallax": .75},
        }
    return shot

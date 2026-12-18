"""Offline G19 draft compiler: structured prose or lyrics + immutable Wire C.

Usage from the plugin's scripts directory:
  python -B -m bunko_core.novel_to_cuts --script episode.json --timing clock.json --out universe.json

Author script v1 has episode_id, engine_revision (64 hex), canvas_size, cast and scenes.
Cast entries carry unchanged Wire B, calibrated landmarks, a body_sha256 and
visual_bundle_sha256 declared by the caller. Compute the latter with SHA-256 over
compact sorted-key UTF-8 JSON (no terminal newline): manifest and body keys hold
file SHA-256 strings; eye_layers and mouth_layers map the exact Wire B state keys
to each layer file SHA-256. Verify these bytes before executing or reusing a render.
Each scene has scene_id and units (unit_id, kind, text, roles, optional framing,
motion, depth_permille). Text stays in the local source; the draft cites source
IDs, sentence-part ordinals and hashes. It is not a render or GPU submission.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
from fractions import Fraction
from hashlib import sha256
from itertools import accumulate, groupby
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

from .settei_scale_lock import FRAMINGS, lock_anchors, read_settei

FPS = 24
MAX_CUTS = 2048
MAX_FRAMES = 2 * 60 * 60 * FPS
MAX_PARTS = 8192
TIERS = ("tier1_25d_puppet", "tier2_k1k2_flf2v", "tier3_krita_sakuga")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_OUTFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\.json")
_DEVICE = re.compile(r"(?i:con|prn|aux|nul|com[0-9]|lpt[0-9])")
_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;\n]*|[。！？!?；;\n]+")
_MARKERS = {"intro", "buildup", "drop_chorus", "bridge", "outro"}
_MOTION = {"still": 0, "dialogue": 1, "action": 2}
_CLOCK_FIELDS = {"schema_version", "fps", "duration_sec", "bpm", "beat_frames_24fps",
                 "section_markers", "recommended_cut_frames_24fps"}


@dataclass(frozen=True)
class Clock:
    frames: int
    beats: tuple[int, ...]
    recommended: tuple[int, ...]
    markers: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class Part:
    scene_id: str
    unit_id: str
    index: int
    kind: str
    text_sha256: str
    weight: int
    roles: tuple[str, ...]
    framing: str
    motion: str
    depths: tuple[int, ...]

    @property
    def setup(self):
        return (self.scene_id, self.roles, self.framing, self.depths)


def _record(value, required, optional=()):
    if type(value) is not dict or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError("Missing or unknown draft fields")
    return value


def _token(value, pattern, name):
    if type(value) is not str or pattern.fullmatch(value) is None:
        raise ValueError(f"Invalid {name}")
    return value


def _real(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def _ordinals(values, frames):
    if (type(values) is not list or not 1 <= len(values) <= frames
            or any(type(x) is not int or not 0 <= x < frames for x in values)
            or any(x >= y for x, y in zip(values, values[1:]))):
        raise ValueError("Timing ordinals must be increasing, unique and within the episode")
    return tuple(values)


def read_clock(doc):
    _record(doc, _CLOCK_FIELDS)
    if (doc["schema_version"] != "1.0" or type(doc["fps"]) is not int or doc["fps"] != FPS
            or not _real(doc["duration_sec"], 3, MAX_FRAMES / FPS) or not _real(doc["bpm"], 20, 350)):
        raise ValueError("Expected bounded 24 fps MuseWish Wire C")
    raw = Decimal(str(doc["duration_sec"])) * FPS
    # MuseWish serializes duration to six decimals; absorb at most half a microsecond.
    frames = int((raw - Decimal("0.000012")).to_integral_value(rounding=ROUND_CEILING))
    beats = _ordinals(doc["beat_frames_24fps"], frames)
    recommended = _ordinals(doc["recommended_cut_frames_24fps"], frames)
    if recommended[0] != 0:
        raise ValueError("Expected a recommended cut at the episode origin")
    markers = doc["section_markers"]
    if type(markers) is not list or not 1 <= len(markers) <= min(MAX_CUTS, frames):
        raise ValueError("Expected a bounded section list")
    points = []
    for mark in markers:
        _record(mark, {"label", "sec", "frame_24fps"})
        label, sec, frame = mark["label"], mark["sec"], mark["frame_24fps"]
        if (type(label) is not str or label not in _MARKERS or not _real(sec, 0, doc["duration_sec"])
                or type(frame) is not int or abs(sec * FPS - frame) > .500013):
            raise ValueError("Section seconds and frame disagree or the label is unknown")
        points.append((frame, label))
    _ordinals([frame for frame, _ in points], frames)
    if points[0] != (0, "intro"):
        raise ValueError("Expected the introduction at frame zero")
    return Clock(frames, beats, recommended, tuple(points))


def _read_script(doc):
    _record(doc, {"schema_version", "episode_id", "engine_revision", "canvas_size", "cast", "scenes"})
    if doc["schema_version"] != "1.0":
        raise ValueError("Expected author script 1.0")
    episode = _token(doc["episode_id"], _ID, "episode_id")
    revision = _token(doc["engine_revision"], _DIGEST, "engine_revision")
    size, cast, scenes = doc["canvas_size"], doc["cast"], doc["scenes"]
    if type(cast) is not dict or len(cast) > 64:
        raise ValueError("Author script supports up to 64 calibrated roles")
    roster = {_token(k, _ID, "role"): read_settei(k, v) for k, v in cast.items()}
    # Validate the canvas even for an episode with no on-screen characters.
    lock_anchors((), "WS", size, roster)
    if type(scenes) is not list or not 1 <= len(scenes) <= MAX_CUTS:
        raise ValueError("Expected a nonempty scene list")
    parts, scene_ids, unit_ids = [], set(), set()
    text_budget = 1_000_000
    for scene in scenes:
        _record(scene, {"scene_id", "units"})
        scene_id = _token(scene["scene_id"], _ID, "scene_id")
        units = scene["units"]
        if scene_id in scene_ids or type(units) is not list or not 1 <= len(units) <= MAX_PARTS:
            raise ValueError("Expected unique scenes with a nonempty unit list")
        scene_ids.add(scene_id)
        for unit in units:
            _record(unit, {"unit_id", "kind", "text", "roles"}, {"framing", "motion", "depth_permille"})
            unit_id = _token(unit["unit_id"], _ID, "unit_id")
            kind, src, roles = unit["kind"], unit["text"], unit["roles"]
            if (unit_id in unit_ids or type(kind) is not str or kind not in ("paragraph", "lyric")
                    or type(src) is not str or not 1 <= len(src) <= 16_384 or not src.strip()):
                raise ValueError("Expected unique units with bounded structured prose or lyric lines")
            unit_ids.add(unit_id)
            if len(unit_ids) > MAX_PARTS or any(ord(c) < 32 and c not in "\t\n\r" for c in src):
                raise ValueError("Author source exceeds the unit budget or contains control bytes")
            text_budget -= len(src)
            if text_budget < 0:
                raise ValueError("Author source exceeds its total text budget")
            if (type(roles) is not list or not 0 <= len(roles) <= 3
                    or any(type(k) is not str or k not in roster for k in roles) or len(set(roles)) != len(roles)):
                raise ValueError("Each unit needs up to three distinct known roles")
            framing = unit.get("framing", {0: "WS", 1: "CU", 2: "MS", 3: "WS"}[len(roles)])
            motion = unit.get("motion", "dialogue" if roles else "still")
            if type(framing) is not str or framing not in FRAMINGS or type(motion) is not str or motion not in _MOTION:
                raise ValueError("Unknown framing or motion label")
            depth = unit.get("depth_permille", {k: 1000 for k in roles})
            if (type(depth) is not dict or depth.keys() != set(roles)
                    or any(type(d) is not int or not 500 <= d <= 2000 for d in depth.values())):
                raise ValueError("Invalid per-role depth")
            for index, piece in enumerate(_SENTENCE.findall(src), 1):
                # Keep all punctuation and whitespace in the digest; it is not copied to the cut plan.
                try:
                    digest = sha256(piece.encode("utf-8")).hexdigest()
                except UnicodeEncodeError as exc:
                    raise ValueError("Author text is not valid UTF-8") from exc
                parts.append(Part(scene_id, unit_id, index, kind, digest,
                                  max(1, sum(not c.isspace() for c in piece)), tuple(roles), framing,
                                  motion, tuple(depth[k] for k in roles)))
                if len(parts) > MAX_PARTS:
                    raise ValueError("Too many source sentence parts")
    return episode, revision, size, roster, parts


def _group_counts(groups, count):
    weights = [sum(p.weight for p in group) for group in groups]
    assigned = [1] * len(groups)
    if not len(groups) <= count <= sum(map(len, groups)):
        raise ValueError("Cut count would mix camera setups or invent source content")
    for _ in range(count - len(groups)):
        candidates = (i for i, group in enumerate(groups) if assigned[i] < len(group))
        chosen = max(candidates, key=lambda i: (Fraction(weights[i], assigned[i] + 1), -i))
        assigned[chosen] += 1
    return assigned


def _partition(group, count):
    if count == len(group):
        return [(p,) for p in group]
    points = (0, *accumulate(p.weight for p in group))
    last, result = 0, []
    for i in range(1, count):
        lo, hi = last + 1, len(group) - (count - i)
        target = Fraction(points[-1] * i, count)
        at = bisect_left(points, target, lo, hi + 1)
        bound = lambda n: max(lo, min(hi, n))
        split = min({bound(at - 1), bound(at)}, key=lambda j: (abs(points[j] - target), j))
        result.append(group[last:split])
        last = split
    return [*result, group[last:]]


def _cut_frames(clock, weights):
    points = tuple(sorted({0, clock.frames, *clock.beats, *clock.recommended,
                           *(x for x, _ in clock.markers)}))
    preferred = set(clock.recommended)
    mandatory = [bisect_left(points, frame) for frame, _ in clock.markers if frame > 0]
    count = len(weights)
    if len(points) < count + 1 or len(mandatory) > count - 1:
        raise ValueError("The timing grid cannot supply that many cuts while preserving section changes")
    marks, last, locked = [0], 0, 0
    total = sum(weights)
    for num, prefix in enumerate(accumulate(weights[:-1]), 1):
        lo, hi = last + 1, len(points) - 1 - (count - num)
        if locked < len(mandatory):
            hi = min(hi, mandatory[locked])
            if count - num == len(mandatory) - locked:
                lo = mandatory[locked]
        if lo > hi:
            raise ValueError("Timing grid lacks nonempty cuts around required section changes")
        goal = Fraction(clock.frames * prefix, total)
        at = bisect_left(points, goal, lo, hi + 1)
        clamp = lambda n: max(lo, min(hi, n))
        chosen = min({clamp(at - 1), clamp(at)},
                     key=lambda j: (abs(points[j] - goal), points[j] not in preferred, j))
        marks.append(points[chosen])
        last = chosen
        if locked < len(mandatory) and chosen == mandatory[locked]:
            locked += 1
    if locked != len(mandatory):
        raise ValueError("Cannot honor all section markers")
    return (*marks, clock.frames)


def _tiers(groups):
    count = len(groups)
    quota = [count * p // 100 for p in (60, 25, 15)]
    priorities = sorted(range(3), key=lambda i: (-(count * (60, 25, 15)[i] % 100), i))
    for i in priorities[:count - sum(quota)]:
        quota[i] += 1
    order = sorted(range(count), key=lambda i: (
        -max(_MOTION[p.motion] for p in groups[i]), -len(groups[i][0].roles), -len(groups[i]), i))
    values = [TIERS[0]] * count
    for i in order[:quota[2]]:
        values[i] = TIERS[2]
    for i in order[quota[2]:quota[2] + quota[1]]:
        values[i] = TIERS[1]
    return values


def compile_episode(script, timing, requested_count=None):
    """Emit the existing Flow Universe v1 envelope, with a review-only G19 recipe."""
    clock = read_clock(timing)
    episode, revision, size, roster, source = _read_script(script)
    groups = [tuple(g) for _, g in groupby(source, key=lambda p: p.setup)]
    count = requested_count
    if count is None:
        count = min(len(source), MAX_CUTS, max(len(groups), len(clock.recommended), len(clock.markers)))
    if type(count) is not int or not 1 <= count <= MAX_CUTS:
        raise ValueError("Choose a bounded integer cut count")
    assigned = _group_counts(groups, count)
    cards = [card for group, n in zip(groups, assigned, strict=True) for card in _partition(group, n)]
    weights = [sum(p.weight for p in card) for card in cards]
    timeline = _cut_frames(clock, weights)
    tiers = _tiers(cards)
    marker_frames = [frame for frame, _ in clock.markers]
    geometry = {}
    cuts = []
    for i, card in enumerate(cards):
        first = card[0]
        start, end = timeline[i:i + 2]
        camera_key = (first.roles, first.framing, first.depths)
        if camera_key not in geometry:
            geometry[camera_key] = lock_anchors(first.roles, first.framing, size, roster,
                                               dict(zip(first.roles, first.depths, strict=True)))
        section = clock.markers[bisect_right(marker_frames, start) - 1][1]
        cite = [{"unit_id": p.unit_id, "part": p.index, "kind": p.kind, "sha256": p.text_sha256} for p in card]
        recipe = {"draft_kind": "bunko_g19_storyboard", "review_only": True, "canvas_size": list(size),
                  "asset_binding": "declared_visual_bundle_verify_before_render",
                  "scene_id": first.scene_id, "framing": first.framing, "start_frame": start,
                  "section": section, "motion": max((p.motion for p in card), key=_MOTION.get),
                  "source_units": cite, "anchors": geometry[camera_key]}
        if len(canonical(recipe)) > 32_768:
            raise ValueError("A cut exceeds Flow's recipe budget; increase the cut count")
        cuts.append({"cut_id": f"cut_{i+1:04d}", "tier": tiers[i], "duration_frames": end - start,
                     "recipe": recipe, "assets": {role: roster[role].visual_bundle_sha256 for role in first.roles},
                     "depends_on": {}})
    return {"schema_version": "1.0", "episode_id": episode, "fps": FPS,
            "engine_revision": revision, "cuts": cuts}


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                       allow_nan=False) + "\n").encode("utf-8")


def _read_json(path, limit):
    before = path.lstat()
    if not 0 < before.st_size <= limit:
        raise ValueError("Draft input exceeds byte budget")
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400:
        raise ValueError("Use an explicit regular local JSON file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as fh:
        opened = os.fstat(fh.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
            raise ValueError("Draft input changed while opening")
        raw = fh.read(limit + 1)
        closed = os.fstat(fh.fileno())
    captured = {(f.st_size, f.st_mtime_ns, getattr(f, "st_birthtime_ns", 0) if os.name == "nt" else f.st_ctime_ns) for f in (before, opened, closed)}
    if len(captured) != 1 or len(raw) != closed.st_size:
        raise ValueError("Draft input changed while reading")
    if not 0 < len(raw) <= limit:
        raise ValueError("Draft input exceeds byte budget")

    def unique(items):
        out = {}
        for k, v in items:
            if k in out:
                raise ValueError("Duplicate JSON attribute")
            out[k] = v
        return out
    return json.loads(raw, object_pairs_hook=unique)


def _publish_output(path, payload):
    # The caller explicitly selects a private existing output parent. There is no
    # fallback to replace/copy the destination if hard links are unavailable.
    if not _OUTFILE.fullmatch(path.name) or _DEVICE.fullmatch(path.stem):
        raise ValueError("Use a portable new .json output basename")
    parent = path.parent
    entry = parent.lstat()
    if not stat.S_ISDIR(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & 0x400:
        raise ValueError("Use a trusted physical output directory")
    stashed = fingerprint = None
    try:
        with tempfile.NamedTemporaryFile(dir=parent, prefix=".g19-", delete=False) as stream:
            stashed = Path(stream.name)
            fingerprint = os.fstat(stream.fileno())
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if not os.path.samestat(entry, parent.lstat()):
            raise ValueError("Output directory identity changed")
        os.link(stashed, path)
    finally:
        if (stashed is not None and fingerprint is not None and os.path.samestat(entry, parent.lstat())
                and os.path.samestat(fingerprint, stashed.lstat())):
            stashed.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("--script", "--timing", "--out"):
        parser.add_argument(arg, type=Path, required=True)
    parser.add_argument("--count", type=int, default=None)
    args = parser.parse_args(argv)
    try:
        script = _read_json(args.script, 8 * 1024 * 1024)
        timing = _read_json(args.timing, 1024 * 1024)
        draft = compile_episode(script, timing, args.count)
        _publish_output(args.out, canonical(draft))
    except (OSError, ValueError, RecursionError) as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

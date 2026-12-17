"""Reference PNG palette analysis and no-dither PNG remapping."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image

from bunko_core.cel_style import analyze_profile, quantize


def _image(path):
    with Image.open(path, formats=("PNG",)) as im:
        if im.width * im.height > 4_194_304 or getattr(im, "n_frames", 1) != 1:
            raise ValueError("Expected a single PNG frame of at most 4 Mi pixels")
        if im.info.get("icc_profile") or (im.info.get("gamma") is not None and "srgb" not in im.info):
            raise ValueError("Convert tagged source to standard sRGB PNG before using it")
        return np.array(im.convert("RGBA"))


def _json(path):
    with path.open("rb") as fh:
        raw = fh.read(16385)
    if len(raw) > 16384:
        raise ValueError("JSON input exceeds 16 KiB")

    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def reject(value):
        raise ValueError(f"Nonfinite JSON number: {value}")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    a = sub.add_parser("cel-profile")
    a.add_argument("--regions", type=Path, required=True)
    a.add_argument("--profile-id", required=True)
    a.add_argument("--line-width-px", type=float, default=1.5)
    q = sub.add_parser("cel-quantize")
    q.add_argument("--profile", type=Path, required=True)
    for parser in (a, q):
        parser.add_argument("--reference", type=Path, required=True)
        parser.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    try:
        image = _image(args.reference)
        if args.command == "cel-profile":
            profile = analyze_profile(image, _json(args.regions), args.profile_id, args.line_width_px)
            with args.out.open("x", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(profile, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        else:
            pixels, maximum = quantize(image, _json(args.profile))
            with args.out.open("xb") as fh:
                Image.fromarray(pixels).save(fh, format="PNG")
            print(json.dumps({"max_quantized_delta_e2000": maximum}, allow_nan=False))
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

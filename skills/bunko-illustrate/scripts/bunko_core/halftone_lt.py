"""Physical LT three-tone separation and color output, plus lossless RGBA cleanup."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

from .cover_typography import compose_character_sheet_card, compose_cover


def _resize_max_edge(im: Image.Image, max_edge: int | None) -> Image.Image:
    if not max_edge or max_edge <= 0:
        return im
    w, h = im.size
    longest = max(w, h)
    if longest <= max_edge:
        return im
    scale = max_edge / float(longest)
    return im.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)


def render_lt_three_tone(image: Image.Image, *, cell_size: int = 10, angle_deg: float = 45.0,
                         masks: dict[str, np.ndarray] | None = None,
                         halftone: bool = True, density_scale: float = 1.) -> Image.Image:
    """LT separations: dense ink, unprinted paper and circular 15/45% screens.

    Use explicit material masks when available; the RGB classifier is a fallback
    for unsegmented input. All masks are evaluated at the final print size.
    """
    if not 3 <= cell_size <= 256:
        raise ValueError("cell_size must be between 3 and 256 pixels")
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    red, green, blue = np.moveaxis(rgb, -1, 0)
    luma = rgb @ np.array([.299, .587, .114], dtype=np.float32)
    masks = masks or {}
    def material(key, inferred):
        if key not in masks:
            return inferred
        layer = np.asarray(masks[key])
        if layer.shape != luma.shape:
            raise ValueError(f"Incorrect {key} mask size")
        return layer > 0
    # Keep highlights cut out from hair solids rather than flattening them.
    skin = material("skin", (red > green + 5) & (green >= blue - 6) & (red > 155))
    white = material("white", rgb.min(axis=2) >= 230)
    hair = material("hair", luma < 66)
    ink = material("ink", luma < 34) | (hair & (luma < 145))
    skirt = material("skirt", (luma >= 66) & (luma < 155))
    cardigan = material("cardigan", (luma >= 155) & (luma < 230))
    density = np.where(skirt, .45, np.where(cardigan, .15, 0.)).astype(np.float32)
    density = np.clip(density * density_scale, 0, .75)
    density[skin | white | hair] = 0
    if halftone:
        # Quantize the screen vector onto integer pixels. A shared lattice for
        # both densities prevents beat frequencies between the two screens.
        theta = math.radians(angle_deg)
        dx, dy = round(cell_size * math.cos(theta)), round(cell_size * math.sin(theta))
        period = dx*dx + dy*dy
        yy, xx = np.ogrid[:image.height, :image.width]
        u = ((dx*xx + dy*yy + period//2) % period - period//2) / period
        v = ((dx*yy - dy*xx + period//2) % period - period//2) / period
        dots = (u*u + v*v) * math.pi < density
        plate = np.where(ink | dots, 0, 255).astype(np.uint8)
    else:
        plate = np.where(ink, 0, np.rint((1-density)*255)).astype(np.uint8)
    result = Image.fromarray(plate)
    result.info["dpi"] = (600, 600)
    return result


def render_bunko_mono(
    image: Image.Image,
    *,
    black_point: int = 18,
    white_point: int = 236,
    gamma: float = 1.04,
    edge_boost: float = 0.45,
    halftone: bool = True,
    cell_size: int = 6,
    angle_deg: float = 45.0,
    halftone_strength: float = 0.62,
    max_edge: int | None = None,
) -> Image.Image:
    """Compatibility entry: apply print screening after the final resize, never a grey filter."""
    if not 0 <= black_point < white_point <= 255 or gamma <= 0:
        raise ValueError("Invalid black/white point or gamma")
    if not 0 <= edge_boost <= 1 or not 0 <= halftone_strength <= 1:
        raise ValueError("Strength must be in [0, 1]")
    work = _resize_max_edge(image.convert("RGB"), max_edge)
    if (black_point, white_point, gamma) != (18, 236, 1.04):
        levels = np.clip((np.asarray(work, dtype=np.float32)-black_point)/(white_point-black_point), 0, 1)
        work = Image.fromarray(np.rint(255 * levels ** (1/gamma)).astype(np.uint8))
    if edge_boost != .45:
        work = ImageEnhance.Sharpness(work).enhance(1 + edge_boost - .45)
    return render_lt_three_tone(work, cell_size=cell_size, angle_deg=angle_deg,
                                halftone=halftone, density_scale=halftone_strength/.62)


def render_full_color(
    image: Image.Image,
    *,
    max_edge: int | None = None,
    contrast: float = 1.04,
    sharpness: float = 1.08,
) -> Image.Image:
    """Prepare clean full-color light-novel CG plate without oversaturation."""
    work = _resize_max_edge(image.convert("RGB"), max_edge)
    if abs(contrast - 1.0) > 1e-4:
        work = ImageEnhance.Contrast(work).enhance(contrast)
    if abs(sharpness - 1.0) > 1e-4:
        work = ImageEnhance.Sharpness(work).enhance(sharpness)
    return work


def clean_transparent_rgba(
    image: Image.Image,
    *,
    zero_alpha_cutoff: int = 2,
    dehalo: bool = True,
) -> tuple[Image.Image, dict[str, int]]:
    """Zero out hidden RGB noise under transparent pixels & de-halo white fringes."""
    rgba = image.convert("RGBA")
    arr = np.array(rgba, dtype=np.uint8, copy=True)
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3]

    transparent_mask = alpha <= int(zero_alpha_cutoff)
    dirty_transparent_px = int((transparent_mask & (rgb > 0).any(axis=2)).sum())
    alpha[transparent_mask] = 0
    rgb[transparent_mask] = 0

    dehalo_px = 0
    if dehalo:
        fringe = (alpha > 0) & (alpha <= 180) & (rgb > 215).all(axis=2)
        dehalo_px = int(fringe.sum())
        if dehalo_px > 0:
            rgb[fringe] = np.minimum(rgb[fringe], 168)

    arr[:, :, :3] = rgb
    arr[:, :, 3] = alpha
    return Image.fromarray(arr, mode="RGBA"), {
        "dirty_transparent_pixels_zeroed": dirty_transparent_px,
        "fringe_white_pixels_dehaloed": dehalo_px,
    }


def _save_image_clean(im: Image.Image, out_path: Path, quality: int = 94) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ext = out_path.suffix.lower()
    if ext == ".png":
        save_png = clean_transparent_rgba(im)[0] if "A" in im.getbands() else im
        save_png.save(out_path, format="PNG", optimize=True, dpi=(600, 600))
    else:
        save_im = im if im.mode in ("RGB", "L") else im.convert("RGB")
        kwargs: dict[str, Any] = {"format": "JPEG", "quality": quality}
        if save_im.mode == "RGB":
            kwargs["subsampling"] = 0
        save_im.save(out_path, **kwargs)
    return out_path


def process_dual_mode(
    input_path: Path,
    output_base: Path,
    *,
    style_mode: str = "dual",
    halftone: bool = True,
    cell_size: int = 6,
    angle_deg: float = 45.0,
    halftone_strength: float = 0.62,
    black_point: int = 18,
    white_point: int = 236,
    max_edge: int | None = None,
    output_format: str = "jpg",
    quality: int = 94,
    csp_finish: bool = False,
    white_roi: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    """Process one rendered artwork into bunko_mono, full_color, or synchronized dual outputs."""
    if style_mode not in ("bunko_mono", "full_color", "dual"):
        raise ValueError(f"Unsupported style_mode: {style_mode}")
    fmt = output_format.lower().lstrip(".")
    if fmt not in ("jpg", "jpeg", "png"):
        raise ValueError(f"Unsupported output_format: {output_format}")

    if csp_finish and (style_mode == "bunko_mono" or fmt != "png"):
        raise ValueError("CSP finishing requires lossless full_color or dual output (--format png)")
    if white_roi is not None and not csp_finish:
        raise ValueError("A paper probe requires --csp-finish")
    metrics = {}
    with Image.open(input_path) as src_im:
        src_rgb = src_im.convert("RGB")
        outputs: dict[str, str] = {}
        final_size: tuple[int, int] = src_rgb.size

        if style_mode in ("full_color", "dual"):
            color_im = render_full_color(src_rgb, max_edge=max_edge)
            if csp_finish:
                from .csp_finisher import apply_csp_cel_watercolor_finish, compute_deai_forensics
                rgb = np.asarray(_resize_max_edge(src_rgb, max_edge))
                finished = apply_csp_cel_watercolor_finish(rgb)
                metrics = compute_deai_forensics(finished, white_roi=white_roi)
                if white_roi is not None:
                    x0, y0, x1, y1 = white_roi
                    if metrics["white_noise_std"] != 0. or not np.all(finished[y0:y1, x0:x1] == 255):
                        raise ValueError("The selected paper region is not uniformly white")
                color_im = Image.fromarray(finished)
            final_size = color_im.size
            color_path = Path(f"{output_base}_color.{fmt}")
            _save_image_clean(color_im, color_path, quality=quality)
            outputs["color"] = str(color_path)

        if style_mode in ("bunko_mono", "dual"):
            mono_im = render_bunko_mono(
                src_rgb,
                black_point=black_point,
                white_point=white_point,
                halftone=halftone,
                cell_size=cell_size,
                angle_deg=angle_deg,
                halftone_strength=halftone_strength,
                max_edge=max_edge,
            )
            final_size = mono_im.size
            mono_path = Path(f"{output_base}_mono.{fmt}")
            _save_image_clean(mono_im, mono_path, quality=quality)
            outputs["mono"] = str(mono_path)

    return {
        "source": str(input_path),
        "style_mode": style_mode,
        "halftone": halftone,
        "width": final_size[0],
        "height": final_size[1],
        "outputs": outputs,
        **({"forensics": metrics} if metrics else {}),
    }


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Bunko Illustrator Dual-Mode & Halftone Post-Processor")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_proc = sub.add_parser("process", help="Process artwork into bunko_mono, full_color, or dual outputs")
    p_proc.add_argument("--input", type=Path, required=True)
    p_proc.add_argument("--output-base", type=Path, required=True)
    p_proc.add_argument("--style-mode", default="dual", choices=["bunko_mono", "full_color", "dual"])
    p_proc.add_argument("--halftone", action="store_true", default=False)
    p_proc.add_argument("--cell-size", type=int, default=6)
    p_proc.add_argument("--angle", type=float, default=45.0)
    p_proc.add_argument("--halftone-strength", type=float, default=0.62)
    p_proc.add_argument("--max-edge", type=int, default=None)
    p_proc.add_argument("--format", default="jpg", choices=["jpg", "png"])

    p_proc.add_argument("--csp-finish", action="store_true", help="Lossless cel/watercolor finish")
    p_proc.add_argument("--paper-roi", type=int, nargs=4, metavar=("X0", "Y0", "X1", "Y1"),
                        help="Verify unpainted white paper after finishing, in output coordinates")

    guides = sub.add_parser("hand-guides", help="Generate registered 1024px pose/depth guides")
    guides.add_argument("--out-dir", type=Path, required=True)
    guides.add_argument("--pose", choices=["both", "shutter", "palm_up"], default="both")

    p_card = sub.add_parser("char-card", help="Stamp Pillow vector typography & palette swatches on character sheet")
    p_card.add_argument("--input", type=Path, required=True)
    p_card.add_argument("--dna", type=Path, required=True)
    p_card.add_argument("--character", required=True)
    p_card.add_argument("--outfit", default=None)
    p_card.add_argument("--output", type=Path, required=True)

    p_clean = sub.add_parser("clean-rgba", help="Zero out hidden RGB noise in transparent PNGs (60%+ size drop) & de-halo")
    p_clean.add_argument("--input", type=Path, required=True)
    p_clean.add_argument("--output", type=Path, required=True)
    p_clean.add_argument("--no-dehalo", action="store_true")

    jacket = sub.add_parser("cover", help="Typeset a 3:4 book jacket, obi and spine")
    for opt in ("title", "author", "obi"):
        jacket.add_argument("--" + opt, required=True)
    jacket.add_argument("--input", required=True, type=Path)
    jacket.add_argument("--out-dir", required=True, type=Path)
    jacket.add_argument("--font", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "hand-guides":
        from .hand_dual_rail import build_dual_rail
        pose, depth = build_dual_rail(args.pose)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for name, image in (("pose", pose), ("depth", depth)):
            image.save(args.out_dir / f"{args.pose}_{name}.png")
        return 0

    if args.cmd == "cover":
        with Image.open(args.input) as art:
            plates = compose_cover(art, title=args.title, author=args.author, obi=args.obi,
                                   font_path=args.font)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for name, plate in plates.items():
            plate.save(args.out_dir / f"{name}.png", dpi=(600, 600))
        return 0

    if args.cmd == "clean-rgba":
        before_sz = args.input.stat().st_size
        with Image.open(args.input) as raw_im:
            cleaned, stats = clean_transparent_rgba(raw_im, dehalo=not args.no_dehalo)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            cleaned.save(args.output, format="PNG", optimize=True)
        after_sz = args.output.stat().st_size
        saved_pct = round((1.0 - after_sz / max(before_sz, 1)) * 100.0, 2)
        print(
            json.dumps(
                {"input": str(args.input), "output": str(args.output), "bytes_before": before_sz, "bytes_after": after_sz, "saved_pct": saved_pct, **stats},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.cmd == "process":
        res = process_dual_mode(
            args.input,
            args.output_base,
            style_mode=args.style_mode,
            halftone=args.halftone,
            cell_size=args.cell_size,
            angle_deg=args.angle,
            halftone_strength=args.halftone_strength,
            max_edge=args.max_edge,
            output_format=args.format,
            csp_finish=args.csp_finish,
            white_roi=tuple(args.paper_roi) if args.paper_roi else None,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "char-card":
        dna = json.loads(args.dna.read_text(encoding="utf-8"))
        out = compose_character_sheet_card(
            args.input,
            dna,
            character_id=args.character,
            output_path=args.output,
            outfit_key=args.outfit,
        )
        print(f"[CHAR CARD OK] {out}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())

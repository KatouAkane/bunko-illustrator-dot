"""Pillow-only type for book jackets and character sheets; never bake text into a prompt."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

WINDOWS_FONTS_DIR = Path(r"C:\Windows\Fonts")


def _load_cjk_font(kind: str, size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load NotoSerifSC / NotoSansSC with deterministic Windows & PIL fallbacks."""
    if kind == "serif":
        candidates = [
            WINDOWS_FONTS_DIR / "NotoSerifSC-VF.ttf",
            WINDOWS_FONTS_DIR / "simsun.ttc",
            WINDOWS_FONTS_DIR / "msyh.ttc",
        ]
    else:
        candidates = [
            WINDOWS_FONTS_DIR / "NotoSansSC-Medium.otf",
            WINDOWS_FONTS_DIR / "msyhbd.ttc",
            WINDOWS_FONTS_DIR / "msyh.ttc",
        ]

    family = "Serif" if kind == "serif" else "Sans"
    candidates.append(Path(f"/usr/share/fonts/opentype/noto/Noto{family}CJK-Regular.ttc"))
    for font_path in candidates:
        if font_path.exists():
            fnt = ImageFont.truetype(str(font_path), size)
            if bold and hasattr(fnt, "set_variation_by_axes"):
                try:
                    fnt.set_variation_by_axes([700])
                except Exception:
                    pass
            return fnt
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _save_image_clean(im: Image.Image, out_path: Path, quality: int = 94) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ext = out_path.suffix.lower()
    if ext == ".png":
        save_png = im
        save_png.save(out_path, format="PNG", optimize=True)
    else:
        save_im = im if im.mode in ("RGB", "L") else im.convert("RGB")
        kwargs: dict[str, Any] = {"format": "JPEG", "quality": quality}
        if save_im.mode == "RGB":
            kwargs["subsampling"] = 0
        save_im.save(out_path, **kwargs)
    return out_path


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def compose_character_sheet_card(
    art_path: Path,
    dna: dict[str, Any],
    *,
    character_id: str,
    output_path: Path,
    outfit_key: str | None = None,
    bunko_label: str = "SHIOJI BUNKO  ·  CHARACTER DESIGN SHEET",
) -> Path:
    """Stamp clean Pillow vector typography & HEX palette swatches around text-free character art.

    Never overlaps the source artwork: places an editorial header above and a color/expression
    specification footer below using NotoSerifSC & NotoSansSC.
    """
    char_map = {c["id"]: c for c in dna.get("characters", [])}
    if character_id not in char_map:
        raise ValueError(f"Character '{character_id}' not found in visual_dna.json")
    ch = char_map[character_id]

    with Image.open(art_path) as raw:
        art = raw.convert("RGB")
    art_w, art_h = art.size

    header_h = max(118, int(art_h * 0.14))
    footer_h = max(126, int(art_h * 0.15))
    pad_x = max(32, int(art_w * 0.035))
    total_h = header_h + art_h + footer_h

    canvas = Image.new("RGB", (art_w, total_h), (250, 248, 242))
    draw = ImageDraw.Draw(canvas)

    # Top archival header strip
    draw.rectangle([0, 0, art_w, header_h], fill=(24, 34, 52))
    draw.line([(0, header_h - 3), (art_w, header_h - 3)], fill=(214, 168, 92), width=3)

    f_kicker = _load_cjk_font("sans", max(16, int(header_h * 0.15)))
    f_name = _load_cjk_font("serif", max(30, int(header_h * 0.34)), bold=True)
    f_role = _load_cjk_font("sans", max(18, int(header_h * 0.18)))
    f_chip = _load_cjk_font("sans", max(15, int(footer_h * 0.14)))

    draw.text((pad_x, int(header_h * 0.13)), bunko_label, font=f_kicker, fill=(238, 206, 146))
    title_text = f"{ch['name_zh']}  ／  {ch['name_en']}"
    draw.text((pad_x, int(header_h * 0.36)), title_text, font=f_name, fill=(252, 250, 244))

    outfit_note = f"  ｜  服装槽：{outfit_key}" if outfit_key else ""
    draw.text((pad_x, int(header_h * 0.75)), f"{ch['role']}{outfit_note}", font=f_role, fill=(208, 218, 232))

    # Paste raw artwork intact in center band
    canvas.paste(art, (0, header_h))

    # Bottom palette HEX & signature expression bar
    fy = header_h + art_h
    draw.rectangle([0, fy, art_w, total_h], fill=(244, 240, 231))
    draw.line([(0, fy), (art_w, fy)], fill=(214, 168, 92), width=2)

    palette: dict[str, str] = ch.get("palette_hex", {})
    cur_x = pad_x
    swatch_y = fy + int(footer_h * 0.16)
    swatch_sz = max(24, int(footer_h * 0.24))
    for pkey, hex_val in palette.items():
        rgb_col = _hex_to_rgb(hex_val)
        draw.rounded_rectangle(
            [cur_x, swatch_y, cur_x + swatch_sz, swatch_y + swatch_sz],
            radius=4,
            fill=rgb_col,
            outline=(40, 48, 64),
            width=2,
        )
        label = f"{pkey.upper()} {hex_val.upper()}"
        draw.text((cur_x + swatch_sz + 8, swatch_y + 3), label, font=f_chip, fill=(28, 36, 52))
        bbox = draw.textbbox((0, 0), label, font=f_chip)
        cur_x += swatch_sz + (bbox[2] - bbox[0]) + 28
        if cur_x > art_w - pad_x - 120:
            break

    exprs = "  ·  ".join(ch.get("signature_expressions", []))
    draw.text(
        (pad_x, fy + int(footer_h * 0.58)),
        f"表情差分槽：{exprs}",
        font=f_chip,
        fill=(62, 72, 92),
    )

    return _save_image_clean(canvas, output_path, quality=94)




def _centered_line(layer: Image.Image, text: str, font_path: Path | None,
                   *, color: str, max_size: int, kind: str) -> None:
    if not text or not text.strip() or "\n" in text:
        raise ValueError("Typeset one nonempty line per reserved band")
    draw = ImageDraw.Draw(layer)
    for size in range(max_size, 5, -1):
        font = ImageFont.truetype(str(font_path), size) if font_path else _load_cjk_font(kind, size)
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        if right-left <= .92 * layer.width and bottom-top <= .8 * layer.height:
            xy = ((layer.width-left-right)//2, (layer.height-top-bottom)//2)
            draw.text(xy, text, fill=color, font=font)
            return
    raise ValueError("Text cannot fit without clipping; shorten it or use a larger format")


def compose_cover(art: Image.Image, *, title: str, author: str, obi: str,
                  width: int = 1200, spine_px: int = 84,
                  font_path: Path | None = None) -> dict[str, Image.Image]:
    """Return independently printable front, spine, obi and wrapped mockup.

    The artwork is contained, never cropped. Title, byline and obi have reserved
    bands, so typography cannot obscure faces or hands on the source art.
    """
    if width < 180 or width % 3 or spine_px < 16:
        raise ValueError("Width must be a multiple of 3 (>=180), spine >=16 px")
    height = width * 4 // 3
    header, byline, belt = height // 8, height // 16, height // 7
    ivory, ink, garnet = "#FFFCF3", "#192639", "#843E36"
    front = Image.new("RGB", (width, height), ivory)
    title_band = Image.new("RGB", (width, header), ivory)
    author_band = Image.new("RGB", (width, byline), ivory)
    obi_band = Image.new("RGB", (width, belt), garnet)
    spine = Image.new("RGB", (height, spine_px), ink)
    _centered_line(title_band, title, font_path, color=ink, max_size=header*2//3, kind="serif")
    _centered_line(author_band, author, font_path, color=garnet, max_size=byline//2, kind="sans")
    _centered_line(obi_band, obi, font_path, color=ivory, max_size=belt//2, kind="sans")
    _centered_line(spine, f"{title}   /   {author}", font_path, color=ivory,
                   max_size=spine_px*2//3, kind="serif")
    art_height = height - header - byline - belt
    fitted = ImageOps.contain(art.convert("RGB"), (width, art_height), Image.Resampling.LANCZOS)
    front.paste(fitted, ((width-fitted.width)//2, header+(art_height-fitted.height)//2))
    front.paste(title_band, (0, 0))
    front.paste(author_band, (0, height-byline))
    wrapped = front.copy()
    wrapped.paste(obi_band, (0, height-byline-belt))
    return {"cover": front, "spine": spine.transpose(Image.Transpose.ROTATE_270),
            "obi": obi_band, "wrapped": wrapped}

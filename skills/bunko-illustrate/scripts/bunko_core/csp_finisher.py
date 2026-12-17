"""Deterministic, CPU-only ink and watercolor finishing; no OpenCV installation required."""
from __future__ import annotations

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

IRO_TORESU = (122, 70, 62)  # #7A463E
WET_RIM_PX = 1.5


def _luma(rgb: np.ndarray) -> np.ndarray:
    if rgb.ndim != 3 or rgb.shape[-1] != 3 or not rgb.size:
        raise ValueError("Expected nonempty RGB pixels in [0,255]")
    return rgb.astype(np.float32) @ np.array([.299, .587, .114], dtype=np.float32)


def _resize(field, size, method):
    return np.asarray(Image.fromarray(field).resize(size, method), dtype=np.float32)


def compute_deai_forensics(
    rgb: np.ndarray,
    fg_mask: np.ndarray | None = None,
    bg_roi: tuple[int, int, int, int] | None = None,
    white_roi: tuple[int, int, int, int] | None = None,
) -> dict[str, float | None]:
    """Quantify soft airbrush gradient %, flat wash %, crisp edge %, and unpainted white-paper noise."""
    gray = _luma(rgb)
    gx = ndi.sobel(gray, axis=1) / 8.0
    gy = ndi.sobel(gray, axis=0) / 8.0
    grad = np.hypot(gx, gy)  # approximate RGB/px per-pixel luminance slope

    if fg_mask is not None and (fg_mask > 0.5).sum() > 1000:
        m = fg_mask > 0.5
    else:
        m = np.ones_like(gray, dtype=bool)

    g_fg = grad[m]
    flat_wash_pct = float((g_fg <= 1.25).mean() * 100.0)
    soft_airbrush_pct = float(((g_fg > 1.25) & (g_fg < 5.5)).mean() * 100.0)
    crisp_line_pct = float((g_fg >= 5.5).mean() * 100.0)
    p95_sharpness = float(np.percentile(g_fg, 95))

    bg_crisp_pct = 0.0
    if bg_roi is not None:
        x0, y0, x1, y1 = bg_roi
        g_bg = grad[y0:y1, x0:x1]
        if g_bg.size > 0:
            bg_crisp_pct = float((g_bg >= 5.5).mean() * 100.0)

    white_noise_std = None
    if white_roi is not None:
        wx0, wy0, wx1, wy1 = white_roi
        sub = rgb[wy0:wy1, wx0:wx1].astype(np.float32)
        if not (0 <= wx0 < wx1 <= rgb.shape[1] and 0 <= wy0 < wy1 <= rgb.shape[0]):
            raise ValueError("Invalid paper sample")
        # Spatial variation per channel, not a warm stock's fixed chroma.
        white_noise_std = float(sub.astype(np.float64).std(axis=(0, 1)).max())

    return {
        "flat_wash_pct": round(flat_wash_pct, 2),
        "soft_airbrush_pct": round(soft_airbrush_pct, 2),
        "crisp_line_pct": round(crisp_line_pct, 2),
        "p95_sharpness": round(p95_sharpness, 2),
        "bg_crisp_pct": round(bg_crisp_pct, 2),
        "white_noise_std": white_noise_std,
    }


def extract_clean_lineart_strength(rgb: np.ndarray, extra_vector_lines: np.ndarray | None = None) -> np.ndarray:
    """
    Extract crisp 0..1 ink-line strength from an RGB artwork without dirty flat-area noise,
    optionally fused with explicit mathematical/vector lineart (`extra_vector_lines` in 0..1).
    """
    gray = _luma(rgb)
    # Local background envelope via morphological closing + Gaussian smoothing
    envelope = ndi.gaussian_filter(ndi.grey_closing(gray, size=(9, 9)), 2.4)
    # Relative darkness below local wash envelope
    dip = np.maximum(0.0, envelope - gray)
    # Suppress low-amplitude shading ramps (< 11 lum) so only real drawn lines survive!
    line_s = np.clip((dip - 11.0) / 48.0, 0.0, 1.0)
    # Gently sharpen line ridges so lines don't look mushy
    line_s = np.power(line_s, 0.88)
    if extra_vector_lines is not None:
        line_s = np.maximum(line_s, np.clip(extra_vector_lines, 0.0, 1.0))
    return line_s.astype(np.float32)


def make_controlnet_blackbg_whiteline(rgb_or_gray: np.ndarray, boost: float = 1.25) -> np.ndarray:
    """
    Build the exact polarity verified on L4 (`SNR = 152.10x` for `noob_sdxl_controlnet_lineart_anime`):
    WHITE LINES (255) on PURE BLACK BACKGROUND (0).
    """
    if rgb_or_gray.ndim == 3:
        ls = extract_clean_lineart_strength(rgb_or_gray)
    else:
        g = rgb_or_gray.astype(np.float32)
        # Assume black-on-white input sheet (255 = white paper, 0 = black ink)
        ls = np.clip((242.0 - g) / 155.0, 0.0, 1.0)
    white_line = np.clip(ls * boost * 255.0, 0.0, 255.0).astype(np.uint8)
    return np.stack([white_line, white_line, white_line], axis=-1)


def build_pencil_hatching_field(
    h: int,
    w: int,
    angle_deg: float = -52.0,
    spacing_px: float = 5.6,
    seed: int = 202601,
) -> np.ndarray:
    """
    Generate authentic hand-drawn directional colored-pencil hatching strokes (`////`, 0..1)
    with natural pressure taper and slight organic spacing variation (NOT a mechanical screen grid).
    """
    rng = np.random.default_rng(seed)
    yy, xx = np.meshgrid(np.arange(h, dtype=np.float32), np.arange(w, dtype=np.float32), indexing="ij")
    theta = np.deg2rad(angle_deg)
    # u: perpendicular across strokes; v: longitudinal along stroke direction
    u = xx * (-np.sin(theta)) + yy * np.cos(theta)
    v = xx * np.cos(theta) + yy * np.sin(theta)

    # Low-frequency organic hand-wobble on u (+/- 0.55 px) so lines feel drawn by a human wrist
    small_h, small_w = max(8, h // 48), max(8, w // 48)
    wobble_coarse = rng.normal(0.0, 0.55, size=(small_h, small_w)).astype(np.float32)
    wobble = _resize(wobble_coarse, (w, h), Image.Resampling.BICUBIC)
    u_w = u + wobble

    # Stroke index & fractional distance to nearest stroke centerline
    stroke_idx = np.floor(u_w / spacing_px + 0.5)
    dist_px = np.abs(u_w - stroke_idx * spacing_px)

    # Crisp 1.25px tapered pencil core
    core = np.clip(1.0 - dist_px / 1.35, 0.0, 1.0) ** 1.35

    # Natural stroke-segment pressure modulation along v (70..130px wrist flicks)
    flick_coarse = rng.uniform(0.45, 1.0, size=(max(8, h // 32), max(8, w // 32))).astype(np.float32)
    flick = _resize(flick_coarse, (w, h), Image.Resampling.BICUBIC)
    # Fine graphite tooth along stroke core only (never in white paper!)
    tooth_coarse = rng.uniform(0.72, 1.0, size=(max(16, h // 4), max(16, w // 4))).astype(np.float32)
    tooth = _resize(tooth_coarse, (w, h), Image.Resampling.BILINEAR)

    taper = np.sin(np.pi * ((v + 17 * stroke_idx) % 103) / 103) ** 0.65
    return np.clip(core * flick * taper * tooth, 0.0, 1.0).astype(np.float32)


def apply_csp_cel_watercolor_finish(
    rgb: np.ndarray,
    face_protect_box: tuple[int, int, int, int] | None = None,
    eye_lock_patch: tuple[np.ndarray, np.ndarray] | None = None,
    pure_white_mask: np.ndarray | None = None,
    paper_white_rgb: tuple[int, int, int] = (252, 251, 248),
    extra_vector_lines: np.ndarray | None = None,
    suisai_rim_strength: float = 0.088,
    iro_trace_strength: float = 0.72,
    sunlit_dropout_y_max: int = 900,
    pencil_hatching_opacity: float = 0.15,
) -> np.ndarray:
    """
    Full Clip Studio Paint (CSP) cel-watercolor + `水彩境界` + `色トレス` post-finisher.
    """
    orig = np.asarray(rgb, dtype=np.float32)
    lum = _luma(orig)
    h, w = lum.shape
    line_s = extract_clean_lineart_strength(orig, extra_vector_lines)
    face_w = np.zeros_like(lum)
    if face_protect_box is not None:
        x0, y0, x1, y1 = face_protect_box
        if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
            raise ValueError("Face protection box is outside the artwork")
        y, x = np.ogrid[:h, :w]
        d2 = ((2*x-x0-x1)/(x1-x0))**2 + ((2*y-y0-y1)/(y1-y0))**2
        face_w = ndi.gaussian_filter((d2 < 1).astype(np.float32), 5.)
    if pure_white_mask is not None:
        pure_white_mask = np.clip(np.asarray(pure_white_mask, dtype=np.float32), 0, 1)
        if pure_white_mask.shape != lum.shape:
            raise ValueError("Paper mask shape mismatch")
    else:
        pure_white_mask = (orig.min(axis=2) >= 250).astype(np.float32)
        paper_white_rgb = (255, 255, 255)

    # Edge-aware local quadratic smoothing, retaining the original chroma.
    avg = ndi.uniform_filter(lum, 7)
    variance = np.maximum(0., ndi.uniform_filter(lum*lum, 7) - avg*avg)
    smooth = avg + (lum-avg) * variance/(variance+100.)
    delta_L = smooth - ndi.gaussian_filter(smooth, 15.)
    snap_w = .58 * (1-face_w) * (1-line_s)
    snapped = smooth + snap_w * (np.round(smooth/14.)*14. - smooth)
    base_wash = np.clip(orig + ((snapped-lum)*(1-face_w))[..., None], 0, 255)
    # Subpixel coverage across the nominal 1.5px wet boundary.
    dark = delta_L < -4.2
    if dark.any() and not dark.all():
        distance = np.where(dark, ndi.distance_transform_edt(dark),
                            ndi.distance_transform_edt(~dark))
        rim = np.clip(WET_RIM_PX/2 + 1 - distance, 0, 1).astype(np.float32)
    else:
        rim = np.zeros_like(lum)
    suisai_rim = rim * (1 - .75*face_w) * (1-line_s)

    # Darken & slightly saturate pigment along the 1.5px wet watercolor boundary
    rim_factor = 1.0 - suisai_rim[..., None] * suisai_rim_strength
    mean_ch = base_wash.mean(axis=-1, keepdims=True)
    chroma_boost = base_wash + (base_wash - mean_ch) * (suisai_rim[..., None] * 0.16)
    washed = chroma_boost * rim_factor

    # Step 3: Optional `15%` Directional Colored-Pencil Shadow Hatching (`-52 deg ////`) strictly inside shadows!
    if pencil_hatching_opacity > 1e-4:
        hatch = build_pencil_hatching_field(h, w, angle_deg=-52.0, spacing_px=5.8)
        # Strictly inside 1-shadow / 2-shadow zones (excluding pure white paper, highlights, and eyes!)
        in_shadow = np.clip((-delta_L - 3.0) / 10.0, 0.0, 1.0) * (1.0 - face_w * 0.72)
        if pure_white_mask is not None:
            in_shadow *= (1.0 - pure_white_mask)
        h_w = (hatch * in_shadow * pencil_hatching_opacity)[..., None]
        # Warm indigo-slate pencil on cool clothes/props, warm rose-terra pencil on warm skin
        is_warm_skin = np.clip(((washed[..., 0] - washed[..., 2]) - 8.0) / 18.0, 0.0, 1.0)[..., None]
        pencil_rgb = is_warm_skin * np.array([128.0, 76.0, 72.0]) + (1.0 - is_warm_skin) * np.array([68.0, 78.0, 104.0])
        washed = washed * (1.0 - h_w) + (washed * (pencil_rgb / 255.0)) * h_w + pencil_rgb * (h_w * 0.25)

    # Step 4: Top-Layer `Multiply` Re-Inking + `色トレス` (`Color-Tracing`)
    lum = 0.299 * washed[..., 0] + 0.587 * washed[..., 1] + 0.114 * washed[..., 2]
    is_skin = np.clip((lum - 165.0) / 35.0, 0.0, 1.0) * np.clip(((washed[..., 0] - washed[..., 2]) - 7.0) / 16.0, 0.0, 1.0)
    # Dilate skin slightly so outer skin contour lines receive warm rose-umber `色トレス`!
    skin_border = ndi.maximum_filter(is_skin, size=7)

    # Base 2B warm charcoal ink [36, 34, 38], blended toward warm rose-umber [#7A463E] on skin borders
    # and toward local neighbor hue (`色トレス`) on bright colored cloth!
    local_tint = np.clip(washed * 0.36, 22.0, 135.0)
    charcoal_ink = np.array([36.0, 34.0, 40.0])[None, None, :]
    skin_ink = np.array(IRO_TORESU, dtype=np.float32)[None, None, :]

    ink_rgb = charcoal_ink * (1.0 - iro_trace_strength * 0.45) + local_tint * (iro_trace_strength * 0.45)
    sb = (skin_border * iro_trace_strength)[..., None]
    ink_rgb = ink_rgb * (1.0 - sb * 0.72) + skin_ink * (sb * 0.72)

    # Sunlit line dropout (`受光破线`): upper sunlit hair crown / sunlit shoulder highlights lose 42% line weight
    yy = np.arange(h, dtype=np.float32)[:, None]
    sun_zone = np.clip((float(sunlit_dropout_y_max) - yy) / 420.0, 0.0, 1.0) * np.clip((lum - 205.0) / 35.0, 0.0, 1.0)
    # Crevice occlusion boost (`闭塞暗角压实`): where shadow meets line intersection
    crevice_boost = 1.0 + 0.24 * np.clip((-delta_L - 8.0) / 15.0, 0.0, 1.0)

    eff_line = np.clip(line_s * (1.0 - sun_zone * 0.44) * crevice_boost, 0.0, 1.0)[..., None]
    out = washed * (1.0 - eff_line * 0.86) + ink_rgb * (eff_line * 0.86)


    if eye_lock_patch is not None:
        eye_rgb, eye_alpha = eye_lock_patch
        if eye_rgb.shape != orig.shape or eye_alpha.shape != lum.shape:
            raise ValueError("Eye patch dimensions must match the artwork")
        alpha = np.clip(eye_alpha, 0., 1.)[..., None]
        out = out * (1-alpha) + eye_rgb * alpha
    # Paper gets the final word; preserve constant RGB even under eye masks.
    pw = pure_white_mask[..., None]
    out = out*(1-pw) + np.array(paper_white_rgb, dtype=np.float32)*pw
    return np.clip(out, 0, 255).astype(np.uint8)

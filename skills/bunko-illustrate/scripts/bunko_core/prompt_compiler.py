"""Compile portable shot specifications. Never substitute a second image engine."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from .schema import (
    DATA_DIR, FORBIDDEN_TEXT_DRAW_PATTERNS, HARDWARE_TIER_RESOLUTIONS,
    REF_WEIGHT_DEFAULT, REF_WEIGHT_MAX, REF_WEIGHT_MIN,
    REQUIRED_TEXT_SEPARATION_NEGATIVE_TAGS, SHOT_RESOLUTIONS, WEIGHTED_TAG_RE,
    BunkoCompilerError, CompiledShotSpec, GuardrailBlockError, GuardrailDiagnostic,
    TextSeparationViolationError, VisualDnaFirstError, VisualDnaValidationError,
    validate_visual_dna,
)
from .style_vault import DanbooruDictionary, style_tags

_PROHIBITED = re.compile(
    r"banana[\s_.-]*3|image[\s_\-]*generator|\.vrm\b|\bvroid\b|"
    r"(?:head|neck)[\s_\-]*(?:cut|paste|swap|composite)|paste.{0,16}head|"
    r"(?:颈部|脖子|肩膀).{0,8}(?:抠头|拼贴|贴头)|抠头(?:贴肩|拼贴)?",
    re.IGNORECASE,
)


def check_redlines(*fragments: str) -> None:
    for part in fragments:
        if _PROHIBITED.search(unicodedata.normalize("NFKC", part)):
            raise GuardrailBlockError([GuardrailDiagnostic(
                "E_NON_NATIVE_IMAGE", "BLOCK", None,
                "禁止外部生图替代、人体人偶及颈部拼贴。", "只使用原生 Comfy 工作流。",
            )])


def _literal(text: str) -> str:
    return re.sub(r"(?<!\\)([()])", r"\\\1", text.replace("_", " "))


def normalize_noobai(text: str) -> str:
    """Keep weighted syntax, escape literal parentheses and remove ambiguous tokens."""
    check_redlines(text)
    if re.search(r"\bBREAK\b|[\[\]]", text):
        raise BunkoCompilerError("Use two native conditioning inputs and (tag:weight)")
    result = []
    for raw in re.split(r"[,，\n]+", text):
        raw = raw.strip()
        if not raw or re.search(r"\b(?:paper|sheet|joints|crown|unbuttoned|8k|absurdres|photorealistic)\b", raw, re.I):
            continue
        match = WEIGHTED_TAG_RE.fullmatch(raw)
        if match:
            weight = min(1.12, max(0.20, float(match[2])))
            result.append(f"({_literal(match[1])}:{weight:g})")
        else:
            result.append(_literal(raw))
    return ", ".join(dict.fromkeys(result))


def load_registry():
    path = DATA_DIR / "prompt_registry.book01_verified.json"
    return json.loads(path.read_text(encoding="utf-8"))


def check_unescaped_nested_parens(text: str) -> list[str]:
    """Detect broken unescaped nested parens inside weighted tags like (artist:ask_(askzy):0.42)."""
    errors = []
    depth = 0
    for i, ch in enumerate(text):
        prev = text[i - 1] if i > 0 else ""
        if ch == "(" and prev != "\\":
            depth += 1
            if depth > 1:
                errors.append(f"Unescaped nested '(' at pos {i}: ...{text[max(0, i-18):i+22]}...")
        elif ch == ")" and prev != "\\":
            depth -= 1
            if depth < 0:
                errors.append(f"Unmatched ')' at pos {i}")
                depth = 0
    if depth != 0:
        errors.append(f"Unbalanced parentheses depth={depth}")
    return errors


def compile_noobai_chunks(mode: str = "s3_h4_watercolor", outfit: str = "summer_uniform", extra_pose: str = "", include_default_hair: bool = True) -> dict:
    reg = load_registry()
    eng = reg["engines"]["noobai_vpred_10"]
    ch = reg["characters"]["hayakawa_sumino"]

    hair_part = f", {ch['triggers']['default_hair']}" if include_default_hair else ""
    chunk_a_style_and_id = f"{eng['quality_prefix']}, {ch['triggers']['id_core']}{hair_part}, {eng['style_heads'][mode]}"
    outfit_tags = ch["wardrobe_slots"][outfit]["tags"]
    chunk_b_wardrobe_and_pose = f"{outfit_tags}, {extra_pose}".strip(", ")

    neg_parts = [eng["negative_base"], eng["negative_guards"]["hayakawa_canon"]]
    if mode != "s3_h4_watercolor":
        neg_parts.append(eng["negative_guards"]["bunko_mono"])
    negative = ", ".join(neg_parts)

    return {
        "chunk_a_style_and_id": normalize_noobai(chunk_a_style_and_id),
        "chunk_b_wardrobe_and_pose": normalize_noobai(chunk_b_wardrobe_and_pose),
        "negative": negative,
        "regional_couples": ch["regional_attention_couples"],
    }


def compile_local_hand_slr_prompts(mode: str = "s3_h4_watercolor") -> dict:
    reg = load_registry()
    eng = reg["engines"]["noobai_vpred_10"]
    slr = reg["props_bank"]["grandpa_silver_halide_slr"]

    noobai_pos = f"{eng['quality_prefix']}, {eng['style_heads'][mode]}, {slr['noobai_local_hold_tags']}"
    noobai_neg = f"{eng['negative_base']}, {eng['negative_guards']['slr_and_hands']}, face, eyes, portrait, hair, skirt"
    return {
        "flux_fill_pos": slr["flux_fill_local_hold_nl"],
        "flux_fill_neg": reg["engines"]["flux1_fill_dev"]["negative_prompt"],
        "noobai_local_pos": normalize_noobai(noobai_pos),
        "noobai_local_neg": noobai_neg,
    }


def _check_text_separation(scene_text: str) -> None:
    for pattern in FORBIDDEN_TEXT_DRAW_PATTERNS:
        m = pattern.search(scene_text)
        if m:
            raise TextSeparationViolationError(
                f"Text-Art Physical Separation violation: prompt fragment '{m.group(0)}' asks diffusion model to "
                f"render text/title/digits. Keep art 100% text-free and stamp typography via Pillow."
            )


def _deterministic_seed(shot_id: str, book_id: str) -> int:
    digest = hashlib.sha256(f"{book_id}::{shot_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % 2_147_483_647


def _align8(value: int) -> int:
    return max(256, (int(value) // 8) * 8)


def compile_shot_spec(
    dna: dict[str, Any],
    *,
    shot_id: str,
    shot_type: str = "insert",
    character_ids: list[str] | None = None,
    outfit_map: dict[str, str] | None = None,
    default_outfit: str | None = None,
    expression: str | None = None,
    prop_ids: list[str] | None = None,
    scene: str = "",
    style_mode: str = "bunko_mono",
    engine: str = "auto",
    tier: str = "balanced_864p",
    seed: int | None = None,
    ref_weight: float = REF_WEIGHT_DEFAULT,
    width: int | None = None,
    height: int | None = None,
    upscale_factor: float = 1.0,
    allow_unlocked_draft: bool = False,
    dictionary: DanbooruDictionary | None = None,
    style_lib: Path | str | None = None,
    style_id: str | None = None,
) -> CompiledShotSpec:
    """Compile a shot definition against frozen Visual DNA into deterministic prompts & metadata."""
    check_redlines(engine, scene, expression or "")
    if not re.fullmatch(r"[\w-]{1,128}", shot_id):
        raise BunkoCompilerError("shot_id must be a safe filename component")
    dna_errors = validate_visual_dna(dna)
    if dna_errors:
        raise VisualDnaValidationError("; ".join(dna_errors))

    if shot_type not in ("character_sheet", "prop_sheet", "cover", "frontispiece", "insert"):
        raise BunkoCompilerError(f"Unsupported shot_type: {shot_type}")
    if style_mode not in ("bunko_mono", "full_color", "dual"):
        raise BunkoCompilerError(f"Unsupported style_mode: {style_mode}")
    if tier not in HARDWARE_TIER_RESOLUTIONS:
        raise BunkoCompilerError(f"Unsupported tier: {tier}")
    if not (REF_WEIGHT_MIN <= ref_weight <= REF_WEIGHT_MAX):
        raise BunkoCompilerError(
            f"ref_weight must be within [{REF_WEIGHT_MIN}, {REF_WEIGHT_MAX}] per PROJECT_RULES §3.2 (got {ref_weight})"
        )

    _check_text_separation(scene)
    danbooru = dictionary or DanbooruDictionary.load_default()

    char_index = {c["id"]: c for c in dna["characters"]}
    prop_index = {p["id"]: p for p in dna["signature_props"]}

    selected_char_ids = list(character_ids or [])
    selected_prop_ids = list(prop_ids or [])
    warnings: list[str] = []

    selected_chars: list[dict[str, Any]] = []
    for cid in selected_char_ids:
        if cid not in char_index:
            raise BunkoCompilerError(f"Unknown character id '{cid}' in visual_dna.json")
        selected_chars.append(char_index[cid])

    selected_props: list[dict[str, Any]] = []
    for pid in selected_prop_ids:
        if pid not in prop_index:
            raise BunkoCompilerError(f"Unknown signature_prop id '{pid}' in visual_dna.json")
        selected_props.append(prop_index[pid])

    # Visual DNA First enforcement: Step B shots require locked_ref_image unless explicitly bypassed for draft
    locked_refs: list[str] = []
    missing_refs: list[str] = []
    for ch in selected_chars:
        if ch.get("locked_ref_image"):
            locked_refs.append(str(ch["locked_ref_image"]))
        else:
            missing_refs.append(ch["id"])

    if shot_type in ("cover", "frontispiece", "insert") and missing_refs:
        if not allow_unlocked_draft:
            raise VisualDnaFirstError(
                f"Visual DNA First blocked Step B '{shot_type}' shot '{shot_id}': characters {missing_refs} "
                f"have no locked_ref_image yet. Render Step A character_sheet and lock references first "
                f"(or pass allow_unlocked_draft=True for prototype exploration)."
            )
        warnings.append(
            f"Running unlocked draft for {missing_refs}; lock Step A character sheets before final publication."
        )

    # Dual-engine auto routing
    v_prediction = engine == "noobai" or (
        engine == "auto" and dna["schema_version"] == "2.0.0"
        and not (shot_type == "prop_sheet" and not selected_chars)
    )
    if len(selected_chars) > 3 or len(set(selected_char_ids)) != len(selected_char_ids):
        raise BunkoCompilerError("Provide up to three distinct characters per shot")
    if engine == "auto":
        if shot_type == "prop_sheet" and not selected_chars:
            arch = "krea2"
        else:
            arch = "illustrious"
    elif engine in ("illustrious", "illustrious_sdxl", "noobai"):
        arch = "illustrious"
    elif engine in ("krea2", "krea2_turbo"):
        arch = "krea2"
    else:
        raise BunkoCompilerError(f"Unsupported engine: {engine}")

    base_w, base_h = SHOT_RESOLUTIONS[arch][shot_type]
    resolved_w = _align8(width if width is not None else base_w)
    resolved_h = _align8(height if height is not None else base_h)
    resolved_seed = seed if seed is not None else _deterministic_seed(shot_id, dna["book_id"])

    art_dir = dna["art_direction"]
    outfit_lookup = outfit_map or {}
    palette_swatches: dict[str, dict[str, str]] = {}

    char_fragments: list[str] = []
    char_natural_parts: list[str] = []
    for ch in selected_chars:
        palette_swatches[ch["id"]] = dict(ch["palette_hex"])
        chosen_outfit_key = outfit_lookup.get(ch["id"]) or default_outfit or next(iter(ch["outfits"].keys()))
        if chosen_outfit_key not in ch["outfits"]:
            raise BunkoCompilerError(
                f"Unknown outfit '{chosen_outfit_key}' for character '{ch['id']}' "
                f"(available: {list(ch['outfits'].keys())})"
            )
        outfit_desc = ch["outfits"][chosen_outfit_key]
        id_tags = ch["immutable_identity_tags"]
        if len(selected_chars) > 1:
            id_tags = re.sub(r"\bsolo_focus\b,?\s*", "", id_tags).strip(", ")
        char_fragments.extend([id_tags, outfit_desc])
        char_natural_parts.append(f"{ch['name_en']} ({id_tags}; wearing {outfit_desc})")

    prop_fragments = [p["visual_tags"] for p in selected_props]

    # Shot-specific framing & composition rules
    shot_fragments: list[str] = []
    if shot_type == "character_sheet":
        shot_fragments.append(
            "character sheet, reference sheet, multiple views, full body front view, side view, back view, "
            "four portrait expression thumbnails, clean studio white background, crisp anime character design"
        )
    elif shot_type == "prop_sheet":
        shot_fragments.append(
            "concept art prop turnaround sheet, orthographic views and close-up craftsmanship detail, "
            "clean neutral studio background, crisp product illustration"
        )
    elif shot_type == "cover":
        shot_fragments.append(
            "light novel book cover illustration, vertical 3:4 portrait framing, clean uncluttered upper header "
            "sky margin and spacious lower foreground safe area for typography, expressive focal composition"
        )
    elif shot_type == "frontispiece":
        shot_fragments.append(
            "japanese light novel color frontispiece plate, luminous atmospheric anime illustration, "
            "rich cinematic lighting"
        )
    else:  # insert
        shot_fragments.append("japanese light novel chapter interior illustration, cinematic storytelling framing")

    if expression:
        expr_clean = expression.replace("_", " ").strip()
        shot_fragments.append(expr_clean)

    # Style tags: note `dual` renders a crisp full_color master so mono_halftone produces both tracks seamlessly
    style_tags_raw: list[str] = [art_dir["global_quality_tags"]]
    if style_lib is not None or style_id:
        style_tags_raw.append(style_tags(style_id, style_lib))
    if style_mode == "bunko_mono":
        style_tags_raw.append(art_dir["bunko_mono_style_tags"])

    # Compile prompts per architecture domain
    raw_neg_list = [art_dir["negative_tags"], *REQUIRED_TEXT_SEPARATION_NEGATIVE_TAGS, "lowres", "worst quality"]
    neg_tags = danbooru.compile_tags(raw_neg_list)
    if shot_type in ("character_sheet", "prop_sheet"):
        neg_tags = [t for t in neg_tags if t.lower() != "multiple views"]

    if arch == "illustrious":
        pos_tags = danbooru.compile_tags(
            [*style_tags_raw, *shot_fragments, *char_fragments, *prop_fragments],
            raw_text=scene,
        )
        # Ensure solo_focus is not kept when multiple characters appear
        if len(selected_chars) > 1:
            pos_tags = [t for t in pos_tags if t.lower() not in ("solo", "solo_focus")]
        positive_prompt = ", ".join(pos_tags)
        negative_prompt = ", ".join(neg_tags)
    else:
        # Krea 2 Turbo natural language domain
        narrative_chunks: list[str] = []
        if shot_type == "prop_sheet":
            narrative_chunks.append("Studio concept art turnaround study of vintage handcrafted props.")
        elif shot_type == "cover":
            narrative_chunks.append(
                "Japanese light novel cover artwork with open negative space near the top and bottom edges."
            )
        if char_natural_parts:
            narrative_chunks.append("Subjects: " + "; ".join(char_natural_parts) + ".")
        if prop_fragments:
            narrative_chunks.append("Key props and atmosphere: " + "; ".join(prop_fragments) + ".")
        if scene.strip():
            # Translate any pure Chinese tokens in scene via dict if comma-separated, else preserve natural prose
            narrative_chunks.append(f"Scene direction: {scene.strip()}.")
        if style_mode == "bunko_mono":
            narrative_chunks.append(
                "Monochrome Japanese light novel ink illustration with fine crosshatching, delicate screentone shading, and crisp clean white background."
            )
        else:
            narrative_chunks.append(
                "Delicate translucent anime illustration lighting, crisp linework, soft natural depth of field."
            )
        narrative_chunks.append("Strictly no text, no letters, no kanji, no watermark, no signature anywhere in the image.")
        positive_prompt = " ".join(narrative_chunks)
        pos_tags = danbooru.compile_tags([*char_fragments, *prop_fragments], raw_text=scene)
        negative_prompt = ", ".join(neg_tags)


    check_redlines(positive_prompt, negative_prompt, *locked_refs)
    _check_text_separation(positive_prompt)
    prompt_b = ""
    regions = []
    if v_prediction:
        chunk_a = [*style_tags_raw, *prop_fragments]
        if len(selected_chars) == 1:
            chunk_a.append(char_fragments[0])
        elif len(selected_chars) > 1:
            regions = [normalize_noobai(", ".join(char_fragments[i:i + 2]))
                       for i in range(0, len(char_fragments), 2)]
        positive_prompt = normalize_noobai(", ".join(danbooru.compile_tags(chunk_a)))
        chunk_b = [*shot_fragments]
        if len(selected_chars) == 1:
            chunk_b.insert(0, char_fragments[1])
        prompt_b = normalize_noobai(", ".join(danbooru.compile_tags(chunk_b, raw_text=scene)))
        pos_tags = positive_prompt.split(", ")
    elif arch == "krea2" and (style_id or style_lib is not None):
        positive_prompt += " " + style_tags_raw[1]
        check_redlines(positive_prompt)

    return CompiledShotSpec(
        shot_id=shot_id,
        book_id=dna["book_id"],
        shot_type=shot_type,
        arch=arch,
        style_mode=style_mode,
        tier=tier,
        width=resolved_w,
        height=resolved_h,
        seed=resolved_seed,
        positive_prompt=positive_prompt,
        negative_prompt=negative_prompt,
        positive_tags=pos_tags,
        negative_tags=neg_tags,
        character_ids=selected_char_ids,
        prop_ids=selected_prop_ids,
        locked_ref_images=locked_refs,
        ref_weight=ref_weight,
        palette_swatches=palette_swatches,
        upscale_factor=upscale_factor,
        prompt_b=prompt_b,
        v_prediction=v_prediction,
        regional_prompts=regions,
        local_style_only=style_lib is not None,
        warnings=warnings,
    )

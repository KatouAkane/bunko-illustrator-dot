"""Visual DNA, shared records, and the interoperable character-card v1 envelope."""
from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = SCRIPT_DIR.parent / "data"

# =============================================================================
# RX 9070 XT 16G Hardware Safety Constants (aligned 1:1 with dsh-plugin-comfy-scratch)
# =============================================================================
RX9070XT_LOCKED_VAE_TILE_SIZE = 512
RX9070XT_LOCKED_VAE_OVERLAP = 64
RX9070XT_LOCKED_VAE_TEMPORAL_SIZE = 64
RX9070XT_LOCKED_VAE_TEMPORAL_OVERLAP = 8
RX9070XT_LOCKED_BATCH_SIZE = 1
RX9070XT_LOCKED_CONCURRENCY = 1
KREA2_LOCKED_CFG = 1.0
KREA2_LARGE_MASK_RATIO_THRESHOLD = 0.25

ILLUSTRIOUS_DEFAULT_CKPT = "Illustrious-XL-v2.0.safetensors"
ILLUSTRIOUS_DEFAULT_STEPS = 24
ILLUSTRIOUS_DEFAULT_CFG = 5.5
ILLUSTRIOUS_DEFAULT_SAMPLER = "euler_ancestral"
ILLUSTRIOUS_DEFAULT_SCHEDULER = "karras"

KREA2_DEFAULT_UNET = "krea2_turbo_fp8_scaled.safetensors"
KREA2_DEFAULT_CLIP = "qwen3vl_4b_fp8_scaled.safetensors"
KREA2_DEFAULT_VAE = "qwen_image_vae.safetensors"
KREA2_DEFAULT_STEPS = 12
KREA2_DEFAULT_SAMPLER = "euler"
KREA2_DEFAULT_SCHEDULER = "simple"

REF_WEIGHT_MIN = 0.65
REF_WEIGHT_MAX = 0.80
REF_WEIGHT_DEFAULT = 0.72

SAMPLER_NODE_CLASSES = frozenset(
    {"KSampler", "KSamplerAdvanced", "SamplerCustom", "SamplerCustomAdvanced"}
)
LATENT_UPSCALE_NODE_CLASSES = frozenset({"LatentUpscale", "LatentUpscaleBy"})
INPAINT_NODE_CLASSES = frozenset({"VAEEncodeForInpaint", "InpaintModelConditioning"})

REQUIRED_TEXT_SEPARATION_NEGATIVE_TAGS = (
    "text",
    "watermark",
    "signature",
    "kanji",
    "letters",
    "logo",
)

FORBIDDEN_TEXT_DRAW_PATTERNS = (
    re.compile(r"(?:绘制|写上|印上|渲染|加上).{0,8}(?:书名|标题|作者名|台账数字|汉字|腰封文字|文字)"),
    re.compile(r"(?:书名|作者名|台账数字|腰封文字)(?:文字|排印|渲染)"),
    re.compile(
        r"\b(?:render|draw|write|inscribe)\s+(?:chinese\s+)?(?:text|kanji|title|author\s+name|book\s+title|numbers)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:title\s+typography|chinese\s+title\s+text|kanji\s+title)\b", re.IGNORECASE),
)

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
WEIGHTED_TAG_RE = re.compile(r"^\((.+):([+-]?(?:\d+(?:\.\d*)?|\.\d+))\)$")

# Safe default resolutions (all multiples of 8, single-pass RX 9070 XT tested)
SHOT_RESOLUTIONS: dict[str, dict[str, tuple[int, int]]] = {
    "illustrious": {
        "character_sheet": (1344, 896),
        "prop_sheet": (1152, 896),
        "cover": (960, 1280),
        "frontispiece": (1280, 896),
        "insert": (896, 1200),
    },
    "krea2": {
        "character_sheet": (1536, 864),
        "prop_sheet": (1280, 896),
        "cover": (960, 1280),
        "frontispiece": (1536, 864),
        "insert": (1024, 1344),
    },
}

HARDWARE_TIER_RESOLUTIONS: dict[str, dict[str, tuple[int, int]]] = {
    "safe_720p": {"illustrious": (1152, 648), "krea2": (1280, 720)},
    "balanced_864p": {"illustrious": (1344, 768), "krea2": (1536, 864)},
    "high_1080p": {"illustrious": (1536, 1024), "krea2": (1920, 1080)},
}


# =============================================================================
# Exceptions & Data Models
# =============================================================================
class BunkoCompilerError(RuntimeError):
    """Base error for Visual DNA or RX 9070 XT workflow compilation."""


class VisualDnaValidationError(BunkoCompilerError):
    """Raised when visual_dna.json violates schema rules."""


class VisualDnaFirstError(BunkoCompilerError):
    """Raised when Step B illustration is attempted before Step A locked reference."""


class TextSeparationViolationError(BunkoCompilerError):
    """Raised when a prompt attempts to ask diffusion models to draw text/titles."""


class GuardrailBlockError(BunkoCompilerError):
    """Raised when RX 9070 XT static guardrails block an unsafe ComfyUI graph."""

    def __init__(self, diagnostics: list[GuardrailDiagnostic]) -> None:
        self.diagnostics = diagnostics
        summary = "; ".join(f"[{d.code}] {d.message_zh}" for d in diagnostics if d.severity == "BLOCK")
        super().__init__(f"RX 9070 XT guardrail blocked workflow: {summary}")


@dataclass(frozen=True)
class GuardrailDiagnostic:
    code: str
    severity: str  # "BLOCK" | "WARN" | "INFO"
    node_id: str | None
    message_zh: str
    remediation_zh: str


@dataclass(frozen=True)
class TranslatedTag:
    en_tag: str
    zh_label: str | None
    translated: bool
    category: str | None


@dataclass
class CompiledShotSpec:
    shot_id: str
    book_id: str
    shot_type: str  # character_sheet | prop_sheet | cover | frontispiece | insert
    arch: str  # illustrious | krea2 | noobai
    style_mode: str  # bunko_mono | full_color | dual
    tier: str  # safe_720p | balanced_864p | high_1080p
    width: int
    height: int
    seed: int
    positive_prompt: str
    negative_prompt: str
    positive_tags: list[str]
    negative_tags: list[str]
    character_ids: list[str]
    prop_ids: list[str]
    locked_ref_images: list[str]
    ref_weight: float
    palette_swatches: dict[str, dict[str, str]]
    upscale_factor: float = 1.0
    warnings: list[str] = field(default_factory=list)
    local_style_only: bool = False
    v_prediction: bool = False
    prompt_b: str = ""
    regional_prompts: list[str] = field(default_factory=list)


def validate_visual_dna(dna: dict[str, Any]) -> list[str]:
    """Validate visual_dna.json strictly against the T000 Visual DNA contract."""
    errors: list[str] = []
    if not isinstance(dna, dict):
        return ["visual_dna root must be a JSON object"]

    for req_key in ("schema_version", "book_id", "book_title", "art_direction", "characters", "signature_props"):
        if req_key not in dna:
            errors.append(f"Missing required top-level field: {req_key}")

    if not isinstance(dna.get("book_id"), str) or not dna["book_id"].strip():
        errors.append("book_id must be a non-empty string")
    if not isinstance(dna.get("book_title"), str) or not dna["book_title"].strip():
        errors.append("book_title must be a non-empty string")

    if dna.get("schema_version") not in ("1.0.0", "2.0.0"):
        errors.append("schema_version must be 1.0.0 or 2.0.0")
    art_dir = dna.get("art_direction")
    if not isinstance(art_dir, dict):
        errors.append("art_direction must be an object")
    else:
        for k in ("primary_engine", "fallback_engine", "global_quality_tags", "bunko_mono_style_tags", "negative_tags"):
            if not isinstance(art_dir.get(k), str) or not art_dir[k].strip():
                errors.append(f"art_direction.{k} must be a non-empty string")
        if "hand_biometrics_matrix" in art_dir:
            matrix = art_dir["hand_biometrics_matrix"]
            types = matrix.get("archetypes") if isinstance(matrix, dict) else None
            if not isinstance(types, dict) or not types:
                errors.append("hand_biometrics_matrix must define archetypes")
            else:
                for archetype, data in types.items():
                    if not isinstance(data, dict) or not isinstance(data.get("applies_to"), list):
                        errors.append(f"Invalid hand archetype: {archetype}")
                        continue
                    for key in ("hand_to_face_ratio", "finger_width_to_length"):
                        limits = data.get(key)
                        if not (isinstance(limits, list) and len(limits) == 2 and
                                all(type(v) in (float, int) for v in limits) and
                                0 < limits[0] <= limits[1] <= 1):
                            errors.append(f"Invalid {archetype}.{key}")
        neg_lower = str(art_dir.get("negative_tags", "")).lower()
        for guard_tag in ("text", "watermark"):
            if guard_tag not in neg_lower:
                errors.append(
                    f"art_direction.negative_tags must include '{guard_tag}' (Text-Art Physical Separation rule)"
                )

    chars = dna.get("characters")
    if not isinstance(chars, list) or len(chars) == 0:
        errors.append("characters must be a non-empty list")
    else:
        seen_char_ids: set[str] = set()
        for idx, ch in enumerate(chars):
            if not isinstance(ch, dict):
                errors.append(f"characters[{idx}] must be an object")
                continue
            cid = ch.get("id")
            if not isinstance(cid, str) or not re.match(r"^[a-z0-9_]+$", cid):
                errors.append(f"characters[{idx}].id must match ^[a-z0-9_]+$")
            elif cid in seen_char_ids:
                errors.append(f"Duplicate character id: {cid}")
            else:
                seen_char_ids.add(cid)

            for sfield in ("name_zh", "name_en", "role", "immutable_identity_tags"):
                if not isinstance(ch.get(sfield), str) or not ch[sfield].strip():
                    errors.append(f"characters[{idx}].{sfield} must be a non-empty string")

            palette = ch.get("palette_hex")
            if not isinstance(palette, dict) or len(palette) == 0:
                errors.append(f"characters[{idx}].palette_hex must be a non-empty object")
            else:
                for pkey, pval in palette.items():
                    if not isinstance(pval, str) or not HEX_COLOR_RE.match(pval):
                        errors.append(
                            f"characters[{idx}].palette_hex.{pkey} must be a #RRGGBB hex color (got {pval!r})"
                        )

            outfits = ch.get("outfits")
            if not isinstance(outfits, dict) or len(outfits) == 0:
                errors.append(f"characters[{idx}].outfits must be a non-empty object")
            else:
                for okey, oval in outfits.items():
                    if not isinstance(oval, str) or not oval.strip():
                        errors.append(f"characters[{idx}].outfits.{okey} must be a non-empty string")

            exprs = ch.get("signature_expressions")
            if not isinstance(exprs, list) or len(exprs) == 0 or not all(
                isinstance(e, str) and e.strip() for e in exprs
            ):
                errors.append(f"characters[{idx}].signature_expressions must be a non-empty list of strings")

            locked_ref = ch.get("locked_ref_image")
            if locked_ref is not None and (not isinstance(locked_ref, str) or not locked_ref.strip()):
                errors.append(f"characters[{idx}].locked_ref_image must be null or a non-empty path string")

    props = dna.get("signature_props")
    if not isinstance(props, list):
        errors.append("signature_props must be a list")
    else:
        seen_prop_ids: set[str] = set()
        for idx, prop in enumerate(props):
            if not isinstance(prop, dict):
                errors.append(f"signature_props[{idx}] must be an object")
                continue
            pid = prop.get("id")
            if not isinstance(pid, str) or not re.match(r"^[a-z0-9_]+$", pid):
                errors.append(f"signature_props[{idx}].id must match ^[a-z0-9_]+$")
            elif pid in seen_prop_ids:
                errors.append(f"Duplicate signature_prop id: {pid}")
            else:
                seen_prop_ids.add(pid)
            for pfield in ("name", "visual_tags"):
                if not isinstance(prop.get(pfield), str) or not prop[pfield].strip():
                    errors.append(f"signature_props[{idx}].{pfield} must be a non-empty string")

    return errors


def _slugify_en(name_en: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name_en.lower()).strip("_")
    return slug or fallback


def compile_dna_from_bible(
    book_dir: Path,
    existing_dna: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Bootstrap or refresh `visual_dna.json` from `bible/{world_and_hooks.md, voiceprints.md}`.

    Preserves curated identity tags, outfits, palette, and `locked_ref_image` from `existing_dna`.
    """
    bible_dir = book_dir / "bible"
    world_md = bible_dir / "world_and_hooks.md"
    voice_md = bible_dir / "voiceprints.md"
    if not world_md.exists() and not voice_md.exists():
        raise FileNotFoundError(
            f"Neither world_and_hooks.md nor voiceprints.md found in {bible_dir}"
        )

    world_text = world_md.read_text(encoding="utf-8") if world_md.exists() else ""
    voice_text = voice_md.read_text(encoding="utf-8") if voice_md.exists() else ""

    title_match = re.search(r"正式书名[：:\s*]+《([^》]+)》", world_text)
    book_title = (
        title_match.group(1).strip()
        if title_match
        else (existing_dna.get("book_title") if existing_dna else book_dir.name)
    )

    existing_chars = {
        ch["id"]: ch for ch in (existing_dna or {}).get("characters", []) if isinstance(ch, dict) and "id" in ch
    }
    parsed_chars: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # Parse character table rows from world_and_hooks.md:
    # | **示例男主**<br>（Sample Hero / Sample Protagonist） | 高校 2 年 C 班<br>... | ...
    row_re = re.compile(
        r"^\|\s*\*\*([^*|]+)\*\*\s*(?:<br>)?（[^/）]*/\s*([A-Za-z][A-Za-z\s'-]+?)）\s*\|\s*([^|]+)\|",
        re.MULTILINE,
    )
    for idx, m in enumerate(row_re.finditer(world_text), 1):
        name_zh = re.sub(r"\s+", " ", m.group(1)).strip()
        name_en = re.sub(r"\s+", " ", m.group(2)).strip()
        role_raw = re.sub(r"<br\s*/?>", " · ", m.group(3)).strip()
        cid = _slugify_en(name_en, f"char_{idx:02d}")
        if cid in seen_ids:
            continue
        seen_ids.add(cid)

        if cid in existing_chars:
            parsed_chars.append(existing_chars[cid])
            continue

        # Infer baseline gender tag conservatively from role/context
        role_line = f"{name_zh} {role_raw}"
        is_male = any(k in role_line for k in ("次男", "男生", "少年", "男主"))
        base_subject = "1boy, japanese high school boy" if is_male else "1girl, japanese high school girl"

        parsed_chars.append(
            {
                "id": cid,
                "name_zh": name_zh,
                "name_en": name_en,
                "role": role_raw,
                "immutable_identity_tags": f"{base_subject}, solo_focus, clean anime lineart, expressive eyes",
                "palette_hex": {"hair": "#222630", "eyes": "#3A466B", "accent": "#D8DCE3"},
                "outfits": {
                    "default_uniform": "japanese high school summer uniform, collared shirt, neat silhouette",
                },
                "signature_expressions": ["neutral_poised", "subtle_blush_flustered", "focused_serious"],
                "locked_ref_image": None,
            }
        )

    # Fallback: parse from voiceprints.md table if world_and_hooks had no Romanized table
    if not parsed_chars and voice_text:
        vp_re = re.compile(r"^\|\s*\*\*([^*|]+)\*\*\s*(?:<br>)?（([^）]+)）\s*\|", re.MULTILINE)
        for idx, m in enumerate(vp_re.finditer(voice_text), 1):
            name_zh = m.group(1).strip()
            role_raw = m.group(2).strip()
            cid = f"character_{idx:02d}"
            seen_ids.add(cid)
            if cid in existing_chars:
                parsed_chars.append(existing_chars[cid])
                continue
            parsed_chars.append(
                {
                    "id": cid,
                    "name_zh": name_zh,
                    "name_en": f"Character {idx}",
                    "role": role_raw,
                    "immutable_identity_tags": "1girl, solo_focus, japanese high school student",
                    "palette_hex": {"hair": "#222630", "eyes": "#3A466B"},
                    "outfits": {"default": "japanese high school uniform"},
                    "signature_expressions": ["neutral", "smiling", "serious"],
                    "locked_ref_image": None,
                }
            )

    # Preserve any extra existing characters not found in regex
    for cid, ch in existing_chars.items():
        if cid not in seen_ids:
            parsed_chars.append(ch)

    existing_props = list((existing_dna or {}).get("signature_props", []))
    if not existing_props:
        existing_props = [
            {
                "id": "key_story_prop",
                "name": "核心剧情器物（待细化）",
                "visual_tags": "vintage handheld mechanical artifact, fine metallic texture, studio macro detail",
            }
        ]

    art_direction = (existing_dna or {}).get(
        "art_direction",
        {
            "primary_engine": "illustrious_sdxl",
            "fallback_engine": "pure_comfy_colab_l4",
            "global_quality_tags": (
                "masterpiece, best quality, official art, light novel cover style, "
                "clean crisp lineart, delicate cel shading, soft natural lighting"
            ),
            "bunko_mono_style_tags": (
                "monochrome, greyscale, light novel illustration, manga ink lineart, "
                "delicate screentones, high contrast clean white background, crosshatching"
            ),
            "negative_tags": (
                "text, watermark, signature, kanji, letters, logo, speech bubble, "
                "3d render, photorealistic, bad anatomy, extra fingers, mutated hands, blurry, oversaturated"
            ),
        },
    )

    dna = {
        **(existing_dna or {}),
        "schema_version": (existing_dna or {}).get("schema_version", "1.0.0"),
        "book_id": book_dir.name,
        "book_title": book_title,
        "art_direction": {**art_direction, "fallback_engine": "pure_comfy_colab_l4"},
        "characters": parsed_chars,
        "signature_props": existing_props,
    }
    errors = validate_visual_dna(dna)
    if errors:
        raise VisualDnaValidationError("; ".join(errors))
    return dna



def _require_dna(dna: dict) -> None:
    errors = validate_visual_dna(dna)
    if errors:
        raise VisualDnaValidationError("; ".join(errors))


def _text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise VisualDnaValidationError(f"Invalid {field_name}")
    return value.strip()


def _strings(value: Any, field_name: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list) or not (allow_empty or value):
        raise VisualDnaValidationError(f"Invalid {field_name}")
    return [_text(item, field_name) for item in value]


def _reference(value: Any) -> str | None:
    if value is None:
        return None
    path = _text(value, "referenceImage")
    rel = PureWindowsPath(path)
    if (rel.anchor or ".." in rel.parts or ":" in path or
            rel.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}):
        raise VisualDnaValidationError("referenceImage must name a relative project image")
    return path


def _flat_card(ch: dict) -> dict:
    tags = [tag.strip() for tag in ch["immutable_identity_tags"].split(",") if tag.strip()]
    original = ch.get("card_identity_tags")
    if original and ", ".join(original) == ch["immutable_identity_tags"]:
        tags = original
    return {
        "schemaVersion": 1,
        "id": ch.get("card_id", ch["id"]),
        "name": _text(ch.get("card_name", ch["name_zh"]), "name"),
        "engine": _text(ch.get("card_engine", "illustrious"), "engine"),
        "identityTags": _strings(tags, "identityTags"),
        "paletteHex": list(ch["palette_hex"].values()),
        "referenceImage": _reference(ch.get("locked_ref_image")),
        "views": _strings(ch.get("card_views", []), "views", allow_empty=True),
    }


def export_character_card(dna: dict, character_id: str, *, public_only: bool = False) -> dict:
    """Never export art direction, style manifests, other characters or a local vault."""
    _require_dna(dna)
    ch = next((c for c in dna["characters"] if character_id in (c["id"], c.get("card_id"))), None)
    if ch is None:
        raise VisualDnaValidationError(f"Unknown character: {character_id}")
    card = _flat_card(ch)
    if not public_only:
        # Private, lossless single-character record. The public projection is
        # always at the root for Comfy; it has its own independent version.
        card.update(schema_version=dna["schema_version"], book_id=dna["book_id"],
                    character=copy.deepcopy(ch))
    return card


def _from_flat(card: dict, prior: dict | None) -> dict:
    name = _text(card.get("name"), "name")
    tags = _strings(card.get("identityTags"), "identityTags")
    public_id = _text(card.get("id"), "id")
    palette = _strings(card.get("paletteHex"), "paletteHex")
    keys = list((prior or {}).get("palette_hex", {}))
    if len(keys) != len(palette):
        keys = [f"swatch_{i}" for i in range(len(palette))]
    return {
        "role": "character", "outfits": {"default": "default outfit"},
        "signature_expressions": ["neutral"], "name_en": name,
        **copy.deepcopy(prior or {}),
        "id": _local_id(public_id), "name_zh": name, "card_name": name,
        "card_id": public_id, "card_identity_tags": tags,
        "card_engine": _text(card.get("engine", "illustrious"), "engine"),
        "immutable_identity_tags": ", ".join(tags),
        "palette_hex": dict(zip(keys, palette)),
        "locked_ref_image": _reference(card.get("referenceImage")),
        "card_views": _strings(card.get("views", []), "views", allow_empty=True),
    }


def _local_id(public_id: str) -> str:
    if not re.fullmatch(r"[\w-]{1,256}", public_id):
        raise VisualDnaValidationError("Invalid public character ID")
    if re.fullmatch(r"[a-z0-9_]+", public_id):
        return public_id
    return "card_" + hashlib.sha256(public_id.encode()).hexdigest()[:24]


def ingest_card(dna: dict, card: dict) -> dict:
    """Merge one flat Comfy card or Bunko envelope. No file/network reads, no mutation."""
    _require_dna(dna)
    if not isinstance(card, dict):
        raise VisualDnaValidationError("Character card must be an object")
    version = card.get("schemaVersion", 1)
    if type(version) is not int or version != 1:
        raise VisualDnaValidationError("Unsupported Comfy character-card version")
    if card.get("book_id", dna["book_id"]) != dna["book_id"]:
        raise VisualDnaValidationError("Card belongs to another book")
    if card.get("schema_version", dna["schema_version"]) not in ("1.0.0", "2.0.0"):
        raise VisualDnaValidationError("Unsupported DNA card version")
    result = copy.deepcopy(dna)
    chars = result["characters"]
    raw = card.get("character", card)
    if not isinstance(raw, dict):
        raise VisualDnaValidationError("Invalid character record")
    public_id = _text(raw.get("card_id", raw.get("id")), "id")
    cid = _local_id(public_id)
    if "character" in card and cid != raw.get("id"):
        raise VisualDnaValidationError("Card internal ID mismatch")
    idx = next((i for i, c in enumerate(chars) if c["id"] == cid), None)
    if idx is not None and chars[idx].get("card_id", cid) != public_id:
        raise VisualDnaValidationError("Public ID conflicts with another character")
    if "character" in card:
        record = copy.deepcopy(raw)
    else:
        record = _from_flat(card, chars[idx] if idx is not None else None)
    if idx is None:
        chars.append(record)
    else:
        chars[idx] = record
    _require_dna(result)
    # Never let conflicting public/private identity fields pass silently.
    for key, value in _flat_card(record).items():
        if key in card and card[key] != value:
            raise VisualDnaValidationError(f"Inconsistent character-card {key}")
    return result

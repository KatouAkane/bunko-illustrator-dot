#!/usr/bin/env python3
"""Sync bilingual Danbooru dictionary & curated model packs from sister project
`../dsh-plugin-comfy-scratch` into self-contained JSON assets under `data/`.

Single source of truth: never invent an inconsistent tag dictionary.
"""

from __future__ import annotations

import argparse
import json
import re
import os
import tempfile
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR.parent / "data"
DEFAULT_COMFY_SCRATCH_DIR = SCRIPT_DIR.parents[3] / "dsh-plugin-comfy-scratch"


def discover_source(explicit: Path | None) -> Path:
    """Resolve one local checkout only; never run or fetch its TypeScript."""
    override = explicit or os.environ.get("COMFY_SCRATCH_DIR")
    if override:
        candidates = [Path(override).expanduser()]
    else:
        candidates = [DEFAULT_COMFY_SCRATCH_DIR.with_name("comfy-scratch-studio-dot"),
                      DEFAULT_COMFY_SCRATCH_DIR.with_name("dsh-plugin-comfy-scratch-dot"),
                      DEFAULT_COMFY_SCRATCH_DIR]
    for root in candidates:
        if all((root / "src" / "shared" / f).is_file()
               for f in ("danbooru-zh-dict.ts", "model-packs.ts")):
            return root.resolve()
    raise ValueError("Supply a local Comfy Scratch checkout with --comfy-scratch-dir")


DICT_ENTRY_RE = re.compile(
    r"\{\s*en:\s*'((?:\\'|[^'])*)'\s*,\s*zh:\s*'((?:\\'|[^'])*)'\s*,\s*category:\s*'([a-z_]+)'"
    r"(?:\s*,\s*aliasesZh:\s*\[([^\]]*)\])?\s*,?\s*\}"
)
SINGLE_QUOTED_RE = re.compile(r"'((?:\\'|[^'])*)'")

def _pack_records(body: str):
    """Yield literal records independent of indentation and nested artifacts.

    Not a TS interpreter. Strings, URLs and comments are opaque. Non-literal
    formats must be reviewed instead of silently dropping an asset.
    """
    scanner = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|/\*.*?\*/|//[^\n]*|[{}]", re.S)
    level = 0
    start = 0
    for match in scanner.finditer(body):
        if match[0] == "{":
            if level == 0:
                start = match.start()
            level += 1
        elif match[0] == "}":
            level -= 1
            if level < 0:
                raise ValueError("Malformed model pack: unexpected closing brace")
            if level == 0:
                yield body[start:match.end()]
    if level:
        raise ValueError("Unclosed model pack")



def _unescape_ts_single_quoted(raw: str) -> str:
    return raw.replace(r"\'", "'").replace(r"\\", "\\")


def parse_danbooru_zh_dict_ts(ts_path: Path) -> dict[str, Any]:
    """Parse `src/shared/danbooru-zh-dict.ts` into canonical JSON structure."""
    text = ts_path.read_text(encoding="utf-8")
    array_match = re.search(
        r"export const DANBOORU_BILINGUAL_ENTRIES\s*(?::[^=]+)?=\s*\[(.*?)\n\s*\];",
        text,
        re.DOTALL,
    )
    if not array_match:
        raise ValueError(f"Could not find DANBOORU_BILINGUAL_ENTRIES in {ts_path}")

    body = array_match.group(1)
    entries: list[dict[str, Any]] = []
    seen_en: set[str] = set()
    category_counts: dict[str, int] = {}

    rows = list(DICT_ENTRY_RE.finditer(body))
    expected = len(re.findall(r"\{\s*en\s*:", body))
    if not rows or len(rows) != expected or len(rows) != len(list(_pack_records(body))):
        raise ValueError(f"Incomplete bilingual source: read {len(rows)}/{expected} entries")
    for match in rows:
        en = _unescape_ts_single_quoted(match.group(1)).strip()
        zh = _unescape_ts_single_quoted(match.group(2)).strip()
        category = match.group(3).strip()
        aliases_raw = match.group(4) or ""
        aliases = [
            _unescape_ts_single_quoted(m.group(1)).strip()
            for m in SINGLE_QUOTED_RE.finditer(aliases_raw)
        ]

        en_key = re.sub(r"[_\s]+", " ", en.lower()).strip()
        if not en or not zh:
            raise ValueError("Missing bilingual field")
        if en_key in seen_en:
            continue
        seen_en.add(en_key)

        item: dict[str, Any] = {
            "en": en,
            "zh": zh,
            "category": category,
        }
        if aliases:
            item["aliasesZh"] = aliases
        entries.append(item)
        category_counts[category] = category_counts.get(category, 0) + 1

    return {
        "schema_version": "1.0.0",
        "source": "src/shared/danbooru-zh-dict.ts",
        "entry_count": len(entries),
        "category_counts": category_counts,
        "entries": entries,
    }


def _extract_field(block: str, field: str) -> str | None:
    m = re.search(rf"\b{re.escape(field)}:\s*'((?:\\'|[^'])*)'", block)
    return _unescape_ts_single_quoted(m.group(1)) if m else None


def _extract_number(block: str, field: str) -> float | None:
    m = re.search(rf"\b{re.escape(field)}:\s*([0-9]+(?:\.[0-9]+)?)", block)
    return float(m.group(1)) if m else None


def parse_model_packs_ts(ts_path: Path) -> dict[str, Any]:
    """Parse curated model packs & canvas bindings from `src/shared/model-packs.ts`."""
    text = ts_path.read_text(encoding="utf-8")
    raw_packs_match = re.search(
        r"const RAW_PACKS\s*(?::[^=]+)?=\s*\[(.*?)\n\s*\];",
        text,
        re.DOTALL,
    )
    if not raw_packs_match:
        raise ValueError(f"Could not find RAW_PACKS in {ts_path}")

    body = raw_packs_match.group(1)
    # Resolve only declared, static artifact filenames. Never interpret expressions.
    artifacts = {}
    for decl in re.finditer(r"\b(?:export\s+)?const\s+(\w+)\s*:\s*CuratedModelArtifactFile\s*=\s*\{", text):
        record = next(_pack_records(text[decl.end()-1:]), "")
        filename = _extract_field(record, "filename")
        if filename:
            artifacts[decl[1]] = filename
    packs: list[dict[str, Any]] = []

    expected = len(re.findall(r"\bpackId\s*:", body))
    for block in _pack_records(body):
        pack_id = _extract_field(block, "packId")
        if not pack_id or not pack_id.strip() or any(p["packId"] == pack_id for p in packs):
            raise ValueError("Empty or duplicate model pack ID")
        arch = _extract_field(block, "arch") or "universal"
        category = _extract_field(block, "category") or "unknown"
        title_zh = _extract_field(block, "titleZh") or pack_id
        subtitle_zh = _extract_field(block, "subtitleZh") or ""
        min_vram = _extract_number(block, "minVramGbRecommended")

        binding_match = re.search(r"canvasBinding\s*:\s*\{([^{}]*)\}", block, re.DOTALL)
        binding: dict[str, Any] = {}
        if binding_match:
            btxt = binding_match.group(1)
            for key in ("arch", "ckptName", "unetName", "weightDtype", "clipName", "vaeName"):
                val = _extract_field(btxt, key)
                if val is None and re.search(rf"\b{key}\s*:", btxt):
                    ref = re.search(rf"\b{key}\s*:\s*(\w+)\.filename\s*(?:,|$)", btxt)
                    if not ref or ref[1] not in artifacts:
                        raise ValueError(f"Unresolved binding {pack_id}.{key}")
                    val = artifacts[ref[1]]
                if val is not None:
                    binding[key] = val
            for num_key in ("recommendedSteps", "recommendedCfg"):
                nval = _extract_number(btxt, num_key)
                if nval is not None:
                    binding[num_key] = int(nval) if num_key == "recommendedSteps" else nval

        if re.search(r"\bcanvasBinding\s*:", block) and not binding:
            raise ValueError(f"Unsupported canvasBinding in {pack_id}")
        packs.append(
            {
                "packId": pack_id,
                "category": category,
                "arch": arch,
                "titleZh": title_zh,
                "subtitleZh": subtitle_zh,
                "minVramGbRecommended": int(min_vram) if min_vram is not None else None,
                "canvasBinding": binding,
            }
        )

    if not packs or len(packs) != expected:
        raise ValueError(f"Incomplete model source: read {len(packs)}/{expected} packs")

    def default_for(arch: str, preferred: str) -> str | None:
        choices = [p["packId"] for p in packs if p["arch"] == arch and p["canvasBinding"]]
        return preferred if preferred in choices else next(iter(choices), None)

    return {
        "schema_version": "1.0.0",
        "source": "src/shared/model-packs.ts",
        "pack_count": len(packs),
        "bound_pack_count": sum(bool(p["canvasBinding"]) for p in packs),
        "rx9070xt_defaults": {
            "illustrious_default_pack": default_for("illustrious", "illustrious_xl_v20"),
            "krea2_default_pack": default_for("krea2", "krea2_turbo_fp8"),
            "vae_tile_size": 512,
            "vae_tile_overlap": 64,
            "vae_temporal_size": 64,
            "vae_temporal_overlap": 8,
            "krea2_locked_cfg": 1.0,
            "batch_size": 1,
            "concurrency": 1,
        },
        "packs": packs,
    }


def sync_assets(comfy_scratch_dir: Path, data_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    dict_ts = comfy_scratch_dir / "src" / "shared" / "danbooru-zh-dict.ts"
    packs_ts = comfy_scratch_dir / "src" / "shared" / "model-packs.ts"

    dict_payload = parse_danbooru_zh_dict_ts(dict_ts)
    packs_payload = parse_model_packs_ts(packs_ts)

    data_dir.mkdir(parents=True, exist_ok=True)
    # Fully prepare both JSON files first. Do not truncate previously synced data
    # on a malformed source or serialization failure.
    with tempfile.TemporaryDirectory(dir=data_dir) as scratch:
        staged = []
        for name, data in (("danbooru_zh_dict.json", dict_payload), ("model_packs.json", packs_payload)):
            target = Path(scratch) / name
            target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            staged.append(target)
        for target in staged:
            target.replace(data_dir / target.name)
    return dict_payload, packs_payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync comfy-scratch bilingual dictionary & model packs")
    parser.add_argument(
        "--comfy-scratch-dir",
        type=Path,
        default=None,
        help="Path to sister dsh-plugin-comfy-scratch repository",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DATA_DIR,
        help="Destination directory for generated JSON assets",
    )
    args = parser.parse_args(argv)
    dict_payload, packs_payload = sync_assets(discover_source(args.comfy_scratch_dir), args.data_dir.resolve())
    print(
        f"[SYNC OK] Danbooru entries={dict_payload['entry_count']} | "
        f"Model packs={packs_payload['pack_count']} -> {args.data_dir}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

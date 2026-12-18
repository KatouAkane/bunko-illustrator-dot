#!/usr/bin/env python3
"""Compatibility CLI for notebooks and integrations. No implicit rendering."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from bunko_core.schema import *  # noqa: F401,F403 - legacy public models and constants
from bunko_core.style_vault import DanbooruDictionary, load_model_packs
from bunko_core.prompt_compiler import compile_shot_spec
from bunko_core.recipe_compiler import (
    compile_comfy_workflow, export_comfy_scratch_recipe, export_csrecipe,
    validate_rx9070xt_guardrails,
)
from bunko_core.training import export_lora_training_pack


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Bunko Illustrator Visual DNA & RX 9070 XT Workflow Compiler")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="Validate visual_dna.json")
    p_val.add_argument("--dna", type=Path, required=True)

    p_boot = sub.add_parser("bootstrap", help="Bootstrap visual_dna.json from novel bible")
    p_boot.add_argument("--book-dir", type=Path, required=True)
    p_boot.add_argument("--out", type=Path, required=True)

    p_tag = sub.add_parser("translate-tags", help="Translate Chinese/bilingual tags to Danbooru English tags")
    p_tag.add_argument("text", help="Comma-separated tags (Chinese or English)")

    p_shot = sub.add_parser("compile-shot", help="Compile shot prompts, ComfyUI workflow, and DSH Scratch recipe")
    p_shot.add_argument("--dna", type=Path, required=True)
    p_shot.add_argument("--shot-id", required=True)
    p_shot.add_argument("--shot-type", default="insert", choices=["character_sheet", "prop_sheet", "cover", "frontispiece", "insert"])
    p_shot.add_argument("--characters", nargs="*", default=[])
    p_shot.add_argument("--outfit", default=None)
    p_shot.add_argument("--expression", default=None)
    p_shot.add_argument("--props", nargs="*", default=[])
    p_shot.add_argument("--scene", default="")
    p_shot.add_argument("--style-mode", default="bunko_mono", choices=["bunko_mono", "full_color", "dual"])
    p_shot.add_argument("--engine", default="auto", choices=["auto", "illustrious", "krea2", "noobai"])
    p_shot.add_argument("--style-lib", type=Path, help="Local-only, read-only style JSON")
    p_shot.add_argument("--style-id")
    p_shot.add_argument("--tier", default="balanced_864p", choices=["safe_720p", "balanced_864p", "high_1080p"])
    p_shot.add_argument("--seed", type=int, default=None)
    p_shot.add_argument("--ref-weight", type=float, default=REF_WEIGHT_DEFAULT)
    p_shot.add_argument("--allow-unlocked-draft", action="store_true")
    p_shot.add_argument("--out-dir", type=Path, required=True)

    p_lora = sub.add_parser("export-lora-pack", help="Export Step C cloud ai-toolkit LoRA training pack")
    p_lora.add_argument("--dna", type=Path, required=True)
    p_lora.add_argument("--character", required=True)
    p_lora.add_argument("--images-dir", type=Path, required=True)
    p_lora.add_argument("--out-dir", type=Path, required=True)
    p_lora.add_argument("--base-arch", default="illustrious", choices=["illustrious", "krea2"])
    p_lora.add_argument("--steps", type=int, default=1200)

    for name in ("ingest-card", "export-card"):
        card_cmd = sub.add_parser(name, help="Round-trip a single character with Visual DNA v1/v2")
        card_cmd.add_argument("--dna", type=Path, required=True)
        card_cmd.add_argument("--out", type=Path, required=True)
        if name == "ingest-card":
            card_cmd.add_argument("--card", type=Path, required=True)
        else:
            card_cmd.add_argument("--character", required=True)
            card_cmd.add_argument("--public-only", action="store_true", help="Comfy character fields only")

    args = parser.parse_args(argv)

    if args.cmd in ("ingest-card", "export-card"):
        if args.out.resolve() == args.dna.resolve() or (
                args.cmd == "ingest-card" and args.out.resolve() == args.card.resolve()):
            parser.error("Choose a new output path; source files are never modified")
        try:
            dna = json.loads(args.dna.read_text(encoding="utf-8-sig"))
            if args.cmd == "ingest-card":
                result = ingest_card(dna, json.loads(args.card.read_text(encoding="utf-8-sig")))
            else:
                result = export_character_card(dna, args.character, public_only=args.public_only)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("x", encoding="utf-8") as output:
                json.dump(result, output, ensure_ascii=False, indent=2)
                output.write("\n")
        except (OSError, ValueError, BunkoCompilerError) as exc:
            parser.error(str(exc))
        return 0

    if args.cmd == "validate":
        dna = json.loads(args.dna.read_text(encoding="utf-8"))
        errors = validate_visual_dna(dna)
        if errors:
            for err in errors:
                print(f"[DNA ERROR] {err}", file=sys.stderr)
            return 1
        print(f"[DNA OK] {dna['book_id']} ({len(dna['characters'])} characters, {len(dna['signature_props'])} props)")
        return 0

    if args.cmd == "bootstrap":
        existing = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else None
        dna = compile_dna_from_bible(args.book_dir.resolve(), existing_dna=existing)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(dna, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[BOOTSTRAP OK] Wrote {args.out} ({len(dna['characters'])} characters)")
        return 0

    if args.cmd == "translate-tags":
        danbooru = DanbooruDictionary.load_default()
        compiled = danbooru.compile_tags([], raw_text=args.text)
        print(", ".join(compiled))
        return 0

    if args.cmd == "compile-shot":
        dna = json.loads(args.dna.read_text(encoding="utf-8"))
        shot = compile_shot_spec(
            dna,
            shot_id=args.shot_id,
            shot_type=args.shot_type,
            character_ids=args.characters,
            default_outfit=args.outfit,
            expression=args.expression,
            prop_ids=args.props,
            scene=args.scene,
            style_mode=args.style_mode,
            engine=args.engine, style_lib=args.style_lib, style_id=args.style_id,
            tier=args.tier,
            seed=args.seed,
            ref_weight=args.ref_weight,
            allow_unlocked_draft=args.allow_unlocked_draft,
        )
        comfy_graph = compile_comfy_workflow(shot)
        scratch_recipe = export_csrecipe(shot)

        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / f"{shot.shot_id}_spec.json").write_text(
            json.dumps(asdict(shot), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (args.out_dir / f"{shot.shot_id}_comfy_prompt.json").write_text(
            json.dumps(comfy_graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (args.out_dir / f"{shot.shot_id}.csrecipe.json").write_text(
            json.dumps(scratch_recipe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"[COMPILE OK] {shot.shot_id} | arch={shot.arch} | {shot.width}x{shot.height} | "
            f"seed={shot.seed} | nodes={len(comfy_graph)} -> {args.out_dir}"
        )
        return 0

    if args.cmd == "export-lora-pack":
        dna = json.loads(args.dna.read_text(encoding="utf-8"))
        imgs = [p for p in args.images_dir.iterdir() if p.is_file()]
        precheck = export_lora_training_pack(
            dna,
            character_id=args.character,
            image_paths=imgs,
            out_dir=args.out_dir,
            base_arch=args.base_arch,
            steps=args.steps,
        )
        print(
            f"[LORA PACK OK] {precheck['lora_slug']} | images={precheck['image_count']} | "
            f"requires_human_approval={precheck['requires_human_approval']} -> {args.out_dir}"
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())

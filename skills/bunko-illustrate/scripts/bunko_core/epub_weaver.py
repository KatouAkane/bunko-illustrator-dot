#!/usr/bin/env python3
"""Bunko Illustrator — Single-Source EPUB Illustration Weaver.

Incrementally writes finalized illustration slots (`cover.art_path`,
`illustrations.frontispiece`, `illustrations.character_sheets`,
`illustrations.inserts`) into `publish_volXX.json`, verifies exact原文
`after_match` anchors against `chapter_files`, and invokes `volume_publisher.py`
to build & verify the illustrated EPUB 3.0 bunkobon.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


class WeaverVerificationError(RuntimeError):
    """Raised when insert anchors or illustration image assets fail validation."""


def resolve_novel_workspace_root(manifest_path: Path, manifest: dict[str, Any]) -> Path:
    """Match volume_publisher.py base_dir resolution: `workspace_root` or 2 levels above project dir."""
    if manifest.get("workspace_root"):
        return Path(manifest["workspace_root"]).resolve()
    return manifest_path.resolve().parent.parent.parent


def _load_draft_chapters(base_dir: Path, chapter_files: list[str]) -> list[list[str]]:
    chapters: list[list[str]] = []
    for rel in chapter_files:
        raw = (base_dir / rel).read_text(encoding="utf-8")
        scenes = [s.strip() for s in re.split(r"\n\s*\*\*\*\s*\n", raw.strip()) if s.strip()]
        chapters.append(scenes)
    return chapters


def extract_volume_units(base_dir: Path, chapter_files: list[str]) -> list[tuple[int, str, list[str]]]:
    """Mirror `volume_publisher.py` unit splitting 1:1 (returns 1-based `(unit_index, title, lines)`)."""
    chapters = _load_draft_chapters(base_dir, chapter_files)
    units: list[tuple[int, str, list[str]]] = []
    u_cnt = 0
    for ch_scenes in chapters:
        cur_t = ""
        cur_l: list[str] = []
        for scene in ch_scenes:
            rl = [ln.strip() for ln in scene.splitlines() if ln.strip()]
            if not rl:
                continue
            if rl[0].startswith("# "):
                cur_t = rl[0][2:].strip()
                cur_l.extend(rl[1:])
            elif rl[0].startswith("## "):
                u_cnt += 1
                units.append((u_cnt, cur_t, cur_l))
                cur_t = rl[0][3:].strip()
                cur_l = list(rl[1:])
            else:
                cur_l.append("***")
                cur_l.extend(rl)
        if cur_t:
            u_cnt += 1
            units.append((u_cnt, cur_t, cur_l))
    return units


def normalize_rel_posix(path: Path, base_dir: Path) -> str:
    """Resolve `path` relative to `base_dir` using POSIX forward slashes."""
    resolved = path.resolve() if path.is_absolute() else (base_dir / path).resolve()
    try:
        rel = resolved.relative_to(base_dir.resolve())
        return rel.as_posix()
    except ValueError as exc:
        raise WeaverVerificationError(
            f"Asset path {resolved} is outside novel workspace root {base_dir.resolve()}; "
            f"stage assets under projects/<book>/assets/illust/volXX/ first."
        ) from exc


def stage_asset_into_volume(
    src_path: Path,
    *,
    base_dir: Path,
    book_id: str,
    vol_tag: str = "vol01",
    target_name: str | None = None,
) -> str:
    """Copy an illustration file into `projects/<book_id>/assets/illust/<vol_tag>/` and return POSIX relpath."""
    if not src_path.exists():
        raise FileNotFoundError(f"Illustration source file not found: {src_path}")
    dest_dir = base_dir / "projects" / book_id / "assets" / "illust" / vol_tag
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / (target_name or src_path.name)
    if src_path.resolve() != dest_file.resolve():
        shutil.copy2(src_path, dest_file)
    return normalize_rel_posix(dest_file, base_dir)


def verify_manifest_illustrations(
    manifest: dict[str, Any],
    base_dir: Path,
    *,
    require_files_exist: bool = True,
) -> list[str]:
    """Verify cover, frontispiece, character_sheets, and insert anchors against real chapter drafts."""
    errors: list[str] = []

    cover_art = manifest.get("cover", {}).get("art_path")
    if cover_art and require_files_exist:
        if not (base_dir / cover_art).exists():
            errors.append(f"cover.art_path missing on disk: {cover_art}")

    illust = manifest.get("illustrations", {})
    for idx, item in enumerate(illust.get("frontispiece", [])):
        src = item.get("src", "")
        if not src:
            errors.append(f"illustrations.frontispiece[{idx}] missing 'src'")
        elif require_files_exist and not (base_dir / src).exists():
            errors.append(f"illustrations.frontispiece[{idx}].src missing on disk: {src}")

    for idx, item in enumerate(illust.get("character_sheets", [])):
        src = item.get("src", "")
        if not src:
            errors.append(f"illustrations.character_sheets[{idx}] missing 'src'")
        elif require_files_exist and not (base_dir / src).exists():
            errors.append(f"illustrations.character_sheets[{idx}].src missing on disk: {src}")

    inserts = illust.get("inserts", [])
    if inserts:
        units = extract_volume_units(base_dir, manifest.get("chapter_files", []))
        unit_map = {u_idx: (u_title, u_lines) for u_idx, u_title, u_lines in units}

        for idx, ins in enumerate(inserts):
            u_idx = ins.get("unit_index")
            anchor = ins.get("after_match", "")
            if not isinstance(u_idx, int) or u_idx not in unit_map:
                errors.append(
                    f"illustrations.inserts[{idx}].unit_index={u_idx!r} out of range (1..{len(units)})"
                )
            elif not anchor or not any(anchor in ln for ln in unit_map[u_idx][1]):
                errors.append(
                    f"illustrations.inserts[{idx}] anchor {anchor!r} not found in unit {u_idx} "
                    f"({unit_map[u_idx][0]})"
                )

            src_mono = ins.get("src_mono")
            src_color = ins.get("src_color")
            src_fallback = ins.get("src")
            if not (src_mono or src_color or src_fallback):
                errors.append(f"illustrations.inserts[{idx}] must specify src_mono, src_color, or src")
            elif require_files_exist:
                for key in ("src_mono", "src_color", "src"):
                    val = ins.get(key)
                    if val and not (base_dir / val).exists():
                        errors.append(f"illustrations.inserts[{idx}].{key} missing on disk: {val}")

    return errors


def weave_manifest(
    manifest_path: Path,
    *,
    cover_art_path: str | Path | None = None,
    frontispiece: list[dict[str, Any]] | None = None,
    character_sheets: list[dict[str, Any]] | None = None,
    inserts: list[dict[str, Any]] | None = None,
    replace_lists: bool = False,
    verify_anchors: bool = True,
    require_files_exist: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Incrementally update `publish_volXX.json` illustration slots without clobbering sibling config."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = resolve_novel_workspace_root(manifest_path, manifest)

    def _norm(raw_p: str | Path) -> str:
        return normalize_rel_posix(Path(raw_p), base_dir)

    if cover_art_path is not None:
        manifest.setdefault("cover", {})["art_path"] = _norm(cover_art_path)

    illust = manifest.setdefault("illustrations", {})
    illust.setdefault("frontispiece", [])
    illust.setdefault("character_sheets", [])
    illust.setdefault("inserts", [])

    if frontispiece is not None:
        if replace_lists:
            illust["frontispiece"] = []
        by_src = {item["src"]: i for i, item in enumerate(illust["frontispiece"]) if "src" in item}
        for item in frontispiece:
            norm_item = dict(item)
            norm_item["src"] = _norm(item["src"])
            if norm_item["src"] in by_src:
                illust["frontispiece"][by_src[norm_item["src"]]] = norm_item
            else:
                by_src[norm_item["src"]] = len(illust["frontispiece"])
                illust["frontispiece"].append(norm_item)

    if character_sheets is not None:
        if replace_lists:
            illust["character_sheets"] = []
        by_src = {item["src"]: i for i, item in enumerate(illust["character_sheets"]) if "src" in item}
        for item in character_sheets:
            norm_item = dict(item)
            norm_item["src"] = _norm(item["src"])
            if norm_item["src"] in by_src:
                illust["character_sheets"][by_src[norm_item["src"]]] = norm_item
            else:
                by_src[norm_item["src"]] = len(illust["character_sheets"])
                illust["character_sheets"].append(norm_item)

    if inserts is not None:
        if replace_lists:
            illust["inserts"] = []
        by_key = {
            (int(item["unit_index"]), str(item["after_match"])): i
            for i, item in enumerate(illust["inserts"])
            if "unit_index" in item and "after_match" in item
        }
        for item in inserts:
            norm_item = dict(item)
            norm_item["unit_index"] = int(item["unit_index"])
            for k in ("src_mono", "src_color", "src"):
                if norm_item.get(k):
                    norm_item[k] = _norm(norm_item[k])
            key = (norm_item["unit_index"], str(norm_item["after_match"]))
            if key in by_key:
                illust["inserts"][by_key[key]] = norm_item
            else:
                by_key[key] = len(illust["inserts"])
                illust["inserts"].append(norm_item)
        illust["inserts"].sort(key=lambda x: int(x.get("unit_index", 0)))

    if verify_anchors:
        errs = verify_manifest_illustrations(manifest, base_dir, require_files_exist=require_files_exist)
        if errs:
            raise WeaverVerificationError("Illustration weave verification failed:\n- " + "\n- ".join(errs))

    if not dry_run:
        tmp_path = manifest_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(manifest_path)

    return manifest


def invoke_volume_publisher(
    manifest_path: Path,
    *,
    action: str = "all",
    illust_mode: str = "mono",
    publisher_script: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run novel workspace's `volume_publisher.py` to compile/release/verify the illustrated EPUB."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = resolve_novel_workspace_root(manifest_path, manifest)

    script = publisher_script or (
        base_dir / ".agents" / "skills" / "novel-master-writer" / "scripts" / "volume_publisher.py"
    )
    if not script.exists():
        raise FileNotFoundError(f"volume_publisher.py not found at {script}")

    cmd = [
        sys.executable,
        str(script),
        action,
        "--manifest",
        str(manifest_path.resolve()),
        "--illust-mode",
        illust_mode,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Bunko Illustrator Single-Source EPUB Manifest Weaver")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_verify = sub.add_parser("verify-anchors", help="Verify all illustration anchors & files in publish_volXX.json")
    p_verify.add_argument("--manifest", type=Path, required=True)
    p_verify.add_argument("--ignore-missing-files", action="store_true")

    p_weave = sub.add_parser("weave", help="Apply a weave_plan.json into publish_volXX.json and optionally run volume_publisher.py")
    p_weave.add_argument("--manifest", type=Path, required=True)
    p_weave.add_argument("--plan", type=Path, required=True)
    p_weave.add_argument("--replace-lists", action="store_true")
    p_weave.add_argument("--dry-run", action="store_true")
    p_weave.add_argument("--run-publisher", action="store_true")
    p_weave.add_argument("--publisher-action", default="all", choices=["compile", "release", "verify", "all"])
    p_weave.add_argument("--illust-mode", default="mono", choices=["mono", "color"])
    p_weave.add_argument("--publisher-script", type=Path, default=None)

    args = parser.parse_args(argv)

    if args.cmd == "verify-anchors":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        base_dir = resolve_novel_workspace_root(args.manifest, manifest)
        errs = verify_manifest_illustrations(
            manifest,
            base_dir,
            require_files_exist=not args.ignore_missing_files,
        )
        if errs:
            for e in errs:
                print(f"[ANCHOR ERROR] {e}", file=sys.stderr)
            return 1
        print(f"[ANCHOR OK] {args.manifest.name} verified.")
        return 0

    if args.cmd == "weave":
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        weave_manifest(
            args.manifest,
            cover_art_path=plan.get("cover_art_path"),
            frontispiece=plan.get("frontispiece"),
            character_sheets=plan.get("character_sheets"),
            inserts=plan.get("inserts"),
            replace_lists=args.replace_lists,
            dry_run=args.dry_run,
        )
        print(f"[WEAVE OK] Updated {args.manifest}")
        if args.run_publisher and not args.dry_run:
            proc = invoke_volume_publisher(
                args.manifest,
                action=args.publisher_action,
                illust_mode=args.illust_mode,
                publisher_script=args.publisher_script,
            )
            if proc.stdout:
                print(proc.stdout.strip())
            if proc.stderr:
                print(proc.stderr.strip(), file=sys.stderr)
            return proc.returncode
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())

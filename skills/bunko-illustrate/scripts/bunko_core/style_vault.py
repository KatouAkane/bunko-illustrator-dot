"""Bilingual tags, read-only JSON style selection, and local art profiles."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .schema import DATA_DIR, TranslatedTag, WEIGHTED_TAG_RE


def _norm_key(value: str) -> str:
    return re.sub(r"[_\s]+", " ", value.strip().lower())


class DanbooruDictionary:
    """Bilingual Danbooru tag compiler with exact parity to comfy-scratch."""

    def __init__(self, entries: list[dict[str, Any]], source: str = "danbooru_zh_dict.json") -> None:
        self.entries = entries
        self.source = source
        self._by_name: dict[str, dict[str, Any]] = {}
        for entry in entries:
            names = [entry["en"], entry["zh"], *entry.get("aliasesZh", [])]
            for name in names:
                self._by_name[_norm_key(name)] = entry

    @classmethod
    def load_default(cls, data_dir: Path | None = None) -> DanbooruDictionary:
        path = (data_dir or DATA_DIR) / "danbooru_zh_dict.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        return cls(payload["entries"], source=str(path))

    @property
    def entry_count(self) -> int:
        return len(self.entries)

    def normalize_bare_tag_key(self, raw_tag: str) -> str:
        trimmed = raw_tag.strip()
        m = WEIGHTED_TAG_RE.match(trimmed)
        bare = _norm_key(m.group(1) if m else trimmed)
        entry = self._by_name.get(bare)
        return _norm_key(entry["en"]) if entry else bare

    def translate_tag(self, raw_input: str) -> TranslatedTag:
        trimmed = raw_input.strip()
        if not trimmed:
            return TranslatedTag(en_tag="", zh_label=None, translated=False, category=None)
        m = WEIGHTED_TAG_RE.match(trimmed)
        bare_raw = m.group(1) if m else trimmed
        weight = m.group(2) if m else None
        key = _norm_key(bare_raw)
        entry = self._by_name.get(key)
        if not entry:
            return TranslatedTag(en_tag=trimmed, zh_label=None, translated=False, category=None)

        canonical_en = entry["en"]
        translated = key != _norm_key(canonical_en)
        if translated:
            en_tag = f"({canonical_en}:{weight})" if weight is not None else canonical_en
        else:
            en_tag = trimmed
        return TranslatedTag(
            en_tag=en_tag,
            zh_label=entry["zh"],
            translated=translated,
            category=entry.get("category"),
        )

    def compile_tags(self, raw_tags: list[str] | tuple[str, ...], raw_text: str = "") -> list[str]:
        tokens: list[str] = []
        seen: set[str] = set()

        def push(candidate: str) -> None:
            translated = self.translate_tag(candidate).en_tag
            cleaned = re.sub(r"\s+", " ", translated).strip()
            if not cleaned:
                return
            dedup_key = cleaned.lower()
            if dedup_key in seen:
                return
            seen.add(dedup_key)
            tokens.append(cleaned)

        for tag in raw_tags:
            for part in re.split(r"[,，\n]+", tag):
                push(part)
        for part in re.split(r"[,，\n]+", raw_text):
            push(part)
        return tokens

    def suggest(self, query: str, limit: int = 12) -> list[dict[str, Any]]:
        max_items = max(0, limit)
        if max_items == 0:
            return []
        needle = _norm_key(query)
        if not needle:
            return self.entries[:max_items]

        def all_names(entry: dict[str, Any]) -> list[str]:
            return [_norm_key(n) for n in (entry["en"], entry["zh"], *entry.get("aliasesZh", []))]

        prefix_hits = [e for e in self.entries if any(n.startswith(needle) for n in all_names(e))]
        if len(prefix_hits) >= max_items:
            return prefix_hits[:max_items]
        seen_en = {e["en"] for e in prefix_hits}
        sub_hits = [
            e
            for e in self.entries
            if e["en"] not in seen_en and any(needle in n for n in all_names(e))
        ]
        return [*prefix_hits, *sub_hits][:max_items]


def load_model_packs(data_dir: Path | None = None) -> dict[str, Any]:
    path = (data_dir or DATA_DIR) / "model_packs.json"
    return json.loads(path.read_text(encoding="utf-8"))



BUILTIN_LIBRARY = DATA_DIR / "illust_styles" / "jp_bunko_style_library.json"
MAX_LIBRARY_BYTES = 4 * 1024 * 1024


def _read_json(source: Path | str) -> dict:
    raw = str(source)
    if raw.startswith(("//", "\\\\")) or "://" in raw:
        raise ValueError("Only local JSON files are supported")
    path = Path(source).expanduser().resolve(strict=True)
    if path.suffix.lower() != ".json" or not path.is_file():
        raise ValueError("Style library must be a regular JSON file")
    with path.open("rb") as stream:
        payload = stream.read(MAX_LIBRARY_BYTES + 1)
    if len(payload) > MAX_LIBRARY_BYTES:
        raise ValueError("Style library exceeds 4 MiB")
    data = json.loads(payload.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


def load_style_library(style_lib: Path | str | None = None) -> dict:
    """Explicit external mounts replace (never copy or merge into) the packaged library."""
    data = _read_json(BUILTIN_LIBRARY if style_lib is None else style_lib)
    if not any(data.get(key) for key in ("standalone_styles", "hybrid_recipes",
                                         "illustrator_technique_profiles", "styles")):
        raise ValueError("Empty or unsupported style collection")
    return data


def load_art_profiles() -> dict[str, dict]:
    return {p.stem: _read_json(p) for p in sorted((DATA_DIR / "art_profiles").glob("*.json"))}


def style_tags(style_id: str | None, style_lib: Path | str | None = None) -> str:
    library = load_style_library(style_lib)
    choices = {}
    for key in ("standalone_styles", "hybrid_recipes", "illustrator_technique_profiles", "styles"):
        entries = library.get(key, [])
        if isinstance(entries, dict):
            entries = [{"style_id": k, **(v if isinstance(v, dict) else {"style_tags": v})}
                       for k, v in entries.items()]
        if not isinstance(entries, list):
            raise ValueError("Invalid style list")
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError("Invalid style entry")
            name = item.get("style_id") or item.get("profile_id") or item.get("id")
            if not isinstance(name, str) or not name or name in choices:
                raise ValueError("Missing or duplicate style ID")
            choices[name] = item.get("style_tags") or item.get("artists") or item.get("tags")
    if not style_id and len(choices) == 1:
        style_id = next(iter(choices))
    if not style_id:
        raise ValueError("Select a style using --style-id")
    hits = [key for key in choices if key == style_id or key.startswith(style_id + "_")]
    if style_id in choices:
        hits = [style_id]
    if len(hits) != 1:
        raise ValueError("Unknown or ambiguous style ID")
    value = choices[hits[0]]
    if isinstance(value, list) and all(isinstance(t, str) for t in value):
        value = ", ".join(value)
    if not isinstance(value, str) or not value.strip() or len(value) > 8192:
        raise ValueError("Missing or oversized style tags")
    return value.strip()

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
OFFICIAL_PLUGIN_JSON_WHITELIST = frozenset(
    {
        "name",
        "displayName",
        "version",
        "description",
        "logo",
        "suggestedPrompts",
        "author",
        "homepage",
        "repository",
        "disabled",
    }
)


class TestPluginPackageCompliance(unittest.TestCase):
    def test_plugin_json_whitelist_and_required_fields(self) -> None:
        manifest_path = PLUGIN_ROOT / "plugin.json"
        self.assertTrue(manifest_path.exists(), "plugin.json must exist")
        data = json.loads(manifest_path.read_text(encoding="utf-8"))

        unknown_keys = set(data.keys()) - OFFICIAL_PLUGIN_JSON_WHITELIST
        self.assertEqual(unknown_keys, set(), f"Unexpected top-level plugin.json fields: {unknown_keys}")
        self.assertEqual(data["name"], "bunko-illustrator")
        self.assertTrue(isinstance(data["displayName"], str) and len(data["displayName"]) > 0)
        self.assertTrue(isinstance(data["description"], str) and len(data["description"]) >= 20)
        self.assertEqual(data["logo"], "assets/logo.svg")

        prompts = data.get("suggestedPrompts", [])
        self.assertEqual(len(prompts), 3, "Recommended exactly 3 suggestedPrompts")
        for p in prompts:
            self.assertTrue(isinstance(p, str) and p.strip())

    def test_logo_svg_dimensions_and_viewbox(self) -> None:
        logo_path = PLUGIN_ROOT / "assets" / "logo.svg"
        self.assertTrue(logo_path.exists())
        svg = logo_path.read_text(encoding="utf-8")
        w_match = re.search(r'width="(\d+)"', svg)
        h_match = re.search(r'height="(\d+)"', svg)
        self.assertIsNotNone(w_match)
        self.assertIsNotNone(h_match)
        w, h = int(w_match.group(1)), int(h_match.group(1))
        self.assertEqual(w, h, "Logo must be square")
        self.assertGreaterEqual(w, 128, "Logo must be >= 128x128")
        self.assertIn("viewBox=", svg)

    def test_rules_agents_md_no_frontmatter(self) -> None:
        rules_path = PLUGIN_ROOT / "rules" / "AGENTS.md"
        self.assertTrue(rules_path.exists())
        text = rules_path.read_text(encoding="utf-8")
        self.assertFalse(text.lstrip().startswith("---"), "Plugin rules/AGENTS.md must NOT have YAML frontmatter")
        for keyword in ("visual_dna.json", "VAEDecodeTiled", "512", "NotoSerifSC", "research"):
            self.assertIn(keyword, text)

    def test_skill_md_frontmatter(self) -> None:
        skill_path = PLUGIN_ROOT / "skills" / "bunko-illustrate" / "SKILL.md"
        self.assertTrue(skill_path.exists())
        text = skill_path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        self.assertIn("name: bunko-illustrate", text)
        self.assertIn("description:", text)

    def test_sync_script_respects_lifecycle_ban(self) -> None:
        sync_script = PLUGIN_ROOT / "sync-plugin.ps1"
        self.assertTrue(sync_script.exists())
        text = sync_script.read_text(encoding="utf-8")
        for forbidden in ("config.json", "JetboxWriteState", "DeletePlugin", "InstallCustomization"):
            self.assertNotIn(forbidden, text, f"sync-plugin.ps1 must never touch {forbidden}")
        self.assertIn("customization://bunko-illustrator", text)

    def test_synced_data_assets_present(self) -> None:
        dict_path = PLUGIN_ROOT / "skills" / "bunko-illustrate" / "data" / "danbooru_zh_dict.json"
        packs_path = PLUGIN_ROOT / "skills" / "bunko-illustrate" / "data" / "model_packs.json"
        self.assertTrue(dict_path.exists())
        self.assertTrue(packs_path.exists())

        dict_data = json.loads(dict_path.read_text(encoding="utf-8"))
        packs_data = json.loads(packs_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(dict_data["entry_count"], 644)
        self.assertGreaterEqual(packs_data["pack_count"], 14)
        pack_ids = {p["packId"] for p in packs_data["packs"]}
        self.assertIn("illustrious_xl_v20", pack_ids)
        self.assertIn("krea2_turbo_fp8", pack_ids)


if __name__ == "__main__":
    unittest.main()

"""Exercise real file interchange, not just the in-memory parser."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "bunko-illustrate" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from bunko_core.schema import (VisualDnaValidationError, export_character_card,
                               ingest_card, validate_visual_dna)

IRIS = '{"schemaVersion":1,"id":"iris","name":"Iris","engine":"illustrious","identityTags":["blue eyes"],"paletteHex":["#123456","#ABCDEF"],"referenceImage":"iris_character_sheet.png","views":["front_full","side_portrait"]}'
EXAMPLES = (ROOT / "schemas" / "visual_dna.example_book01.json",
            ROOT / "schemas" / "visual_dna.v2_akane_example.json")


def cli(*args):
    run = subprocess.run([sys.executable, "-B", str(SCRIPTS / "dna_compiler.py"), *map(str, args)],
                         capture_output=True, timeout=15)
    if run.returncode:
        raise AssertionError(run.stderr.decode("utf-8", errors="replace"))


class CardProtocolTests(unittest.TestCase):
    def test_shared_iris_cli_roundtrip_v1_and_v2(self):
        for path, version in zip(EXAMPLES, ("1.0.0", "2.0.0")):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                card = root / "iris.character-card.json"
                card.write_bytes(IRIS.encode("utf-8"))  # no BOM or newline
                original = json.loads(path.read_bytes())
                merged = root / "visual_dna.json"
                cli("ingest-card", "--dna", path, "--card", card, "--out", merged)
                self.assertEqual(card.read_bytes(), IRIS.encode("utf-8"))
                book = json.loads(merged.read_bytes())
                self.assertEqual(book["schema_version"], version)
                self.assertEqual(validate_visual_dna(book), [])
                self.assertEqual(book["art_direction"], original["art_direction"])
                self.assertEqual(book["characters"][:-1], original["characters"])
                iris = book["characters"][-1]
                self.assertEqual(iris["locked_ref_image"], "iris_character_sheet.png")
                self.assertEqual(list(iris["palette_hex"].values()), ["#123456", "#ABCDEF"])
                out = root / "public.character-card.json"
                cli("export-card", "--dna", merged, "--character", "iris", "--out", out, "--public-only")
                self.assertEqual(json.loads(out.read_bytes()), json.loads(IRIS))
                envelope = export_character_card(book, "iris")
                self.assertEqual(envelope["character"], iris)
                self.assertNotIn("art_direction", envelope)
                self.assertEqual(ingest_card(book, envelope), book)
                self.assertEqual(json.loads(path.read_bytes()), original)

    def test_unicode_slug_preserves_single_comma_containing_tag(self):
        original = json.loads(EXAMPLES[0].read_bytes())
        card = dict(json.loads(IRIS), id="星乃-01", identityTags=["blue eyes, short hair"])
        merged = ingest_card(original, card)
        local = merged["characters"][-1]["id"]
        self.assertRegex(local, r"^card_[a-f0-9]{24}$")
        for key in (local, card["id"]):
            self.assertEqual(export_character_card(merged, key, public_only=True), card)
        self.assertEqual(ingest_card(merged, card), merged)
        with self.assertRaises(VisualDnaValidationError):
            ingest_card(merged, dict(card, id=local))

    def test_reject_invalid_or_conflicting_fields_without_mutating_original(self):
        book = json.loads(EXAMPLES[0].read_bytes())
        for patch in ({"id": ".."}, {"referenceImage": "../image.png"},
                      {"referenceImage": "https://example.invalid/image.png"},
                      {"paletteHex": ["not a hex color"]}, {"identityTags": []},
                      {"schemaVersion": True}, {"schemaVersion": 2}):
            with self.subTest(patch=patch), self.assertRaises(VisualDnaValidationError):
                ingest_card(book, dict(json.loads(IRIS), **patch))
        envelope = export_character_card(ingest_card(book, json.loads(IRIS)), "iris")
        with self.assertRaises(VisualDnaValidationError):
            ingest_card(book, dict(envelope, name="Other name"))
        self.assertEqual(book, json.loads(EXAMPLES[0].read_bytes()))


if __name__ == "__main__":
    unittest.main()

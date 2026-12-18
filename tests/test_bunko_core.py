"""CPU-only contracts. No server submission, training, private art or GPU required."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "bunko-illustrate" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from bunko_core import csp_finisher as csp, hand_dual_rail as hands
from bunko_core.colab_l4_bootstrap import build_l4_bundle
from bunko_core.cover_typography import compose_cover
from bunko_core.halftone_lt import render_lt_three_tone
from bunko_core.prompt_compiler import compile_shot_spec, normalize_noobai
from bunko_core.recipe_compiler import (
    compile_comfy_workflow, export_csrecipe, validate_rx9070xt_guardrails,
)
from bunko_core.schema import BunkoCompilerError
from bunko_core.style_vault import load_style_library, style_tags


def shot(n=1, **kwargs):
    book = json.loads((ROOT / "schemas" / "visual_dna.v2_akane_example.json").read_bytes())
    ids = [ch["id"] for ch in book["characters"][:n]]
    book["characters"][0]["locked_ref_image"] = "refs/iris.png"
    return compile_shot_spec(book, shot_id="plate_1", shot_type="insert", style_mode="full_color",
                             character_ids=ids, allow_unlocked_draft=True, **kwargs)


def one(graph, kind):
    node, = [node["inputs"] for node in graph.values() if node["class_type"] == kind]
    return node


class CoreTests(unittest.TestCase):
    def test_two_and_three_character_spatial_graph_vs_review_workspace(self):
        for n in (2, 3):
            with self.subTest(n=n):
                spec = shot(n)
                self.assertTrue(spec.v_prediction)
                graph = compile_comfy_workflow(spec)
                self.assertEqual(one(graph, "ModelSamplingDiscrete")["sampling"], "v_prediction")
                self.assertNotIn("ConditioningCombine", {node["class_type"] for node in graph.values()})
                self.assertEqual(one(graph, "LoadImage")["image"], "iris.png")
                self.assertIn("conditioning_from", one(graph, "ConditioningConcat"))
                regions = one(graph, "AttentionCouplePPM")
                widths = []
                for i in range(1, n+1):
                    text = graph[regions[f"cond_{i}"][0]]["inputs"]["text"]
                    self.assertEqual(text, spec.regional_prompts[i-1])
                    area = graph[regions[f"mask_{i}"][0]]["inputs"]
                    self.assertEqual(area["x"], sum(widths))
                    widths.append(graph[area["source"][0]]["inputs"]["width"])
                self.assertEqual(sum(widths), spec.width)
                recipe = export_csrecipe(spec, inpaint_source_image=r"D:\work\secret\crop.png")
                self.assertNotIn("secret", json.dumps(recipe))
                ws = recipe["workspace"]
                blocks = ws["blocks"]
                self.assertNotIn("lora_1", blocks)
                self.assertEqual(blocks["model_1"]["nextId"], "reference_1")
                self.assertEqual(blocks["reference_1"]["nextId"], "prompt_pos_1")
                self.assertEqual(blocks["reference_1"]["inputs"]["model_in"], "model_1")
                self.assertEqual(blocks["sampler_1"]["inputs"]["model_in"], "model_1")
                self.assertEqual(recipe["dependencies"]["requiredCustomNodes"], ["comfyui_ipadapter_plus"])
                self.assertEqual(blocks["reference_1"]["params"]["imagePath"], "iris.png")
                self.assertEqual(blocks["inpaint_dock_1"]["params"]["imagePath"], "crop.png")
                self.assertIn("layout_notes", ws["detachedRootIds"])
                self.assertTrue(blocks["layout_notes"]["disabled"])
                self.assertIn("on the left:", blocks["prompt_pos_1"]["params"]["text2"])
                seen = set()
                current = ws["rootHatId"]
                while current:
                    self.assertNotIn(current, seen)
                    self.assertNotIn(current, ws["detachedRootIds"])
                    self.assertLessEqual(set(blocks[current]["inputs"].values()), seen)
                    seen.add(current)
                    current = blocks[current].get("nextId")
                self.assertEqual(seen, set(blocks) - set(ws["detachedRootIds"]))

    def test_guardrails_for_vpred_glaze_and_parallel_conditioning(self):
        graph = compile_comfy_workflow(shot())
        sampler = one(graph, "KSampler")
        for value in (.0, .199, float("nan"), 1.1):
            sampler["denoise"] = value
            result = validate_rx9070xt_guardrails(graph, arch="illustrious")
            self.assertIn("E_VPRED_GLAZE", [d.code for d in result if d.severity == "BLOCK"])
        sampler["denoise"] = .2
        self.assertFalse([d for d in validate_rx9070xt_guardrails(graph, arch="noobai") if d.severity == "BLOCK"])
        graph["unsafe"] = {"class_type": "ConditioningCombine", "inputs": {}}
        self.assertIn("E_VPRED_FREEZE", [d.code for d in validate_rx9070xt_guardrails(graph, arch="noobai")])
        with self.assertRaises(BunkoCompilerError):
            normalize_noobai("one BREAK two")

    def test_external_style_never_enters_cloud_bundle(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "external.json"
            raw = b'{"styles":{"demo":{"tags":["teal wash", "crosshatching"]}}}'
            path.write_bytes(raw)
            self.assertEqual(style_tags("demo", path), "teal wash, crosshatching")
            spec = shot(style_lib=path, style_id="demo")
            self.assertIn("teal wash", spec.positive_prompt)
            with self.assertRaises(ValueError):
                build_l4_bundle(spec, root / "out")
            self.assertFalse((root / "out").exists())
            self.assertEqual(raw, path.read_bytes())
        with self.assertRaises(ValueError):
            load_style_library("https://example.invalid/library.json")

    def test_physical_print_screens_are_binary_and_ink_coverage_is_material_specific(self):
        source = np.zeros((280, 280*4, 3), dtype=np.uint8)
        for i, value in enumerate((12, 112, 190, 252)):
            source[:, i*280:(i+1)*280] = value
        paper = render_lt_three_tone(Image.fromarray(source))
        self.assertEqual(paper.info["dpi"], (600, 600))
        plate = np.asarray(paper)
        self.assertEqual(set(np.unique(plate)), {0, 255})
        for section, density in zip(np.hsplit(plate, 4), (1., .45, .15, 0.)):
            self.assertAlmostEqual(float((section == 0).mean()), density, delta=.055)
        jacket = compose_cover(Image.fromarray(source), title="Iris", author="A", obi="01",
                               width=360, spine_px=42)
        self.assertEqual(jacket["cover"].size, (360, 480))
        self.assertEqual(jacket["spine"].size, (42, 480))
        self.assertEqual(jacket["obi"].size, (360, 480//7))
        self.assertNotEqual(jacket["wrapped"].tobytes(), jacket["cover"].tobytes())

    def test_cel_paper_is_constant_after_hatching_and_noise_is_measured(self):
        image = np.full((112, 160, 3), 245, dtype=np.uint8)
        image[42:86, 20:90] = [52, 67, 108]
        image[48:90, 91:124] = [231, 177, 164]
        white = np.zeros(image.shape[:2], dtype=bool)
        white[:20] = True
        self.assertEqual(csp.WET_RIM_PX, 1.5)
        self.assertEqual(csp.IRO_TORESU, (122, 70, 62))
        out = csp.apply_csp_cel_watercolor_finish(image, pure_white_mask=white)
        self.assertTrue(np.all(out[white] == (252, 251, 248)))
        without = csp.apply_csp_cel_watercolor_finish(image, pure_white_mask=white, pencil_hatching_opacity=0.)
        self.assertTrue(np.any(out != without))
        np.testing.assert_array_equal(out, csp.apply_csp_cel_watercolor_finish(image, pure_white_mask=white))
        roi = (0, 0, 160, 20)
        self.assertEqual(csp.compute_deai_forensics(out, white_roi=roi)["white_noise_std"], 0.)
        out[0, 0, 0] = 251
        self.assertGreater(csp.compute_deai_forensics(out, white_roi=roi)["white_noise_std"], 0.)

    def test_dual_rails_and_four_masked_seed_trials(self):
        for side in ("shutter", "palm_up"):
            points = hands.landmarks(side)
            self.assertEqual(points.shape, (21, 2))
            for finger in points[1:].reshape(5, 4, 2):
                lengths = np.linalg.norm(np.diff(finger, axis=0), axis=1)
                np.testing.assert_allclose(lengths / lengths[0], [1., .65, .45], atol=.00001)
        self.assertEqual((hands.RADII[0], hands.RADII[-1]), (11., 5.8))
        pose, depth = hands.build_dual_rail()
        self.assertEqual((pose.mode, depth.mode), ("RGB", "L"))
        self.assertEqual(pose.size, (1024, 1024))
        self.assertEqual(depth.size, pose.size)
        self.assertGreater(len(np.unique(np.asarray(depth))), 16)
        original = np.zeros((1024, 1024, 3), dtype=np.uint8)
        mask = np.zeros((1024, 1024), dtype=np.uint8)
        mask[:16, :16] = 255
        changed = original.copy()
        changed[mask > 0] = 10
        changed[mask == 0] = 255
        with self.assertRaises(AssertionError):
            hands.assert_denoised(original, changed, mask)
        changed[mask > 0] = 11
        def render(graph):
            sample = one(graph, "KSampler")
            self.assertEqual(sample["latent_image"], ["masked", 0])
            self.assertEqual(sample["positive"], ["depth_control", 0])
            self.assertEqual(graph["depth_control"]["inputs"]["positive"], ["pose_control", 0])
            self.assertEqual(graph["pose_control"]["inputs"]["positive"], ["hand_pos", 0])
            self.assertIn("close-up", graph["hand_pos"]["inputs"]["text"])
            return changed
        results = hands.render_candidates(render, compile_comfy_workflow(shot()), original, mask, seed=4,
                                         source="crop.png", mask="alpha.png", pose="pose.png",
                                         depth="depth.png", depth_model="depth.safetensors")
        self.assertEqual([(r[0], r[2]) for r in results], [(i, 11.) for i in range(4, 8)])

    def test_l4_patch_is_fail_closed_scoped_and_idempotent(self):
        from bunko_core.colab_l4_bootstrap import RUN_JOB
        import runpy
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "run_comfy.py"
            script.write_text(RUN_JOB, encoding="utf-8")
            job = runpy.run_path(str(script))  # import only, no launch/network
            patch = job["patch_ppm"]
            sample = ('# preserve me\nnode = io.Schema(node_id="AttentionCouplePPM", '
                      'category="advanced/model", inputs=[])\n')
            actual = patch(sample)
            self.assertEqual(actual.replace("accept_all_inputs=True, ", ""), sample)
            self.assertEqual(actual, patch(actual))
            with self.assertRaises(ValueError):
                patch(sample.replace("AttentionCouplePPM", "OtherNode"))
            with self.assertRaises(ValueError):
                patch(actual.replace("True", "False"))

    def test_csp_and_hand_guides_cli_works_outside_the_repo(self):
        from subprocess import run
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            script = [sys.executable, "-B", str(SCRIPTS / "mono_halftone.py")]
            src = Image.new("RGB", (72, 72), "white")
            src.paste((70, 50, 40), (8, 17, 57, 60))
            src.save(root / "src.png")
            out = run([*script, "process", "--input", "src.png", "--output-base", "processed",
                       "--style-mode", "dual", "--format", "png", "--csp-finish", "--halftone",
                       "--paper-roi", "0", "0", "72", "8"], cwd=root, check=True,
                      timeout=30, capture_output=True)
            self.assertEqual(json.loads(out.stdout)["forensics"]["white_noise_std"], 0.)
            with Image.open(root / "processed_color.png") as color:
                self.assertTrue(np.all(np.asarray(color)[:8] == 255))
            run([*script, "hand-guides", "--out-dir", "guides"], cwd=root, timeout=30, check=True)
            for name in ("both_pose.png", "both_depth.png"):
                with Image.open(root / "guides" / name) as art:
                    self.assertEqual(art.size, (1024, 1024))

    def test_module_limits_and_script_topology(self):
        self.assertFalse((SCRIPTS / "staged_novel_engines").exists())
        for source in (SCRIPTS / "bunko_core").glob("*.py"):
            with self.subTest(source=source.name):
                self.assertLessEqual(len(source.read_text(encoding="utf-8").splitlines()), 800)
        for script in ("dna_compiler", "comfy_runner", "epub_weaver", "mono_halftone"):
            source = (SCRIPTS / (script + ".py")).read_text(encoding="utf-8")
            self.assertLessEqual(len(source.splitlines()), 200 if script == "epub_weaver" else 250)
            self.assertIn("bunko_core.", source)


if __name__ == "__main__":
    unittest.main()

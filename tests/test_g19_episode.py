"""G19 offline functional and scale/camera regression; synthetic sources only."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "bunko-illustrate" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from bunko_core.novel_to_cuts import FRAMINGS, TIERS, canonical, compile_episode, read_clock
from bunko_core.settei_scale_lock import lock_anchors, read_settei


def _digest(s):
    return sha256(s.encode("utf-8")).hexdigest()


def _visual_bundle(role, mouth="original"):
    refs = {"manifest": _digest(role + " puppet manifest"), "body": _digest("declared synthetic body ast " + role),
            "eye_layers": {x: _digest(role + " eye " + x) for x in ("open", "half", "closed")},
            "mouth_layers": {x: _digest(role + " mouth " + x + (mouth if x == "half_a_e" else ""))
                             for x in ("closed", "half_a_e", "open_a_o")}}
    return sha256(json.dumps(refs, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def calibration(role, height):
    return {
        "puppet": {
            "schema_version": "1.0", "character_id": role, "canvas_size": [1280, 720],
            "height_cm": height, "head_pivot_xy": [640, 173],
            "eye_roi": [595, 164, 685, 182], "mouth_roi": [615, 195, 665, 212],
            "body_base_rgba": "body.png", "eye_layers": {x: "eye_" + x + ".png" for x in ("open", "half", "closed")},
            "mouth_layers": {x: "mouth_" + x + ".png" for x in ("closed", "half_a_e", "open_a_o")},
        },
        "landmarks": {"crown": [640, 80], "shoulder": [639, 245], "feet": [640, 700]},
        "body_sha256": _digest("declared synthetic body ast " + role),
        "visual_bundle_sha256": _visual_bundle(role),
    }


def fixture(scenes, units):
    cast = {role: calibration(role, height) for role, height in (("iris", 156), ("twin", 174), ("kai", 190))}
    setups = (
        ("ECU", ["iris"]), ("CU", ["iris", "twin"]), ("MS", ["iris", "twin"]),
        ("FS", ["iris", "twin", "kai"]), ("WS", ["iris", "twin", "kai"]), ("WS", []),
    )
    rows = []
    for i in range(scenes):
        framing, roles = setups[i % len(setups)]
        rows.append({"scene_id": f"scene_{i+1:02d}", "units": [
            {"unit_id": f"s{i+1:02d}_u{j+1:02d}", "kind": "paragraph" if i % 2 else "lyric",
             "text": "合成分镜。循节拍继续！", "roles": list(roles), "framing": framing,
             "motion": ("dialogue", "action", "still")[i % 3],
             "depth_permille": {role: 1000 + n * 100 for n, role in enumerate(roles)}}
            for j in range(units)
        ]})
    return {"schema_version": "1.0", "episode_id": "synthetic_g19", "engine_revision": _digest("draft engine"),
            "canvas_size": [1280, 720], "cast": cast, "scenes": rows}


def clock(frames):
    return {
        "schema_version": "1.0", "fps": 24, "duration_sec": round(frames / 24, 6), "bpm": 120.0,
        "beat_frames_24fps": list(range(0, frames, 12)),
        "recommended_cut_frames_24fps": list(range(0, frames, 48)),
        "section_markers": [{"label": name, "frame_24fps": f, "sec": f / 24} for name, f in
                            (("intro", 0), ("buildup", frames // 3), ("drop_chorus", (2 * frames) // 3))],
    }


class G19EpisodeTests(unittest.TestCase):
    def verify_episode(self, doc, frames, count, counts):
        self.assertEqual(set(doc), {"schema_version", "episode_id", "fps", "engine_revision", "cuts"})
        self.assertEqual((doc["schema_version"], doc["fps"]), ("1.0", 24))
        self.assertEqual(len(doc["cuts"]), count)
        self.assertEqual(len({c["cut_id"] for c in doc["cuts"]}), count)
        self.assertEqual(Counter(c["tier"] for c in doc["cuts"]), dict(zip(TIERS, counts, strict=True)))
        cursor = 0
        starts = set()
        for cut in doc["cuts"]:
            self.assertEqual(set(cut), {"cut_id", "tier", "duration_frames", "recipe", "assets", "depends_on"})
            self.assertEqual(cut["recipe"]["start_frame"], cursor)
            self.assertTrue(cut["recipe"]["review_only"])
            self.assertGreater(cut["duration_frames"], 0)
            self.assertEqual(cut["depends_on"], {})
            starts.add(cursor)
            cursor += cut["duration_frames"]
        self.assertEqual(cursor, frames)
        self.assertTrue({0, frames // 3, (2 * frames) // 3} <= starts)

    def test_twelve_cards_cover_all_framings_roles_and_source_sentences(self):
        source, timing = fixture(6, 1), clock(288)
        before = canonical(source), canonical(timing)
        output = compile_episode(source, timing, 12)
        self.verify_episode(output, 288, 12, (7, 3, 2))
        self.assertEqual({c["recipe"]["framing"] for c in output["cuts"]}, set(FRAMINGS))
        self.assertEqual({len(c["recipe"]["anchors"]) for c in output["cuts"]}, {0, 1, 2, 3})
        source_ids = {(u["unit_id"], part) for scene in source["scenes"] for u in scene["units"] for part in (1, 2)}
        emitted = [p for c in output["cuts"] for p in c["recipe"]["source_units"]]
        self.assertEqual({(p["unit_id"], p["part"]) for p in emitted}, source_ids)
        self.assertEqual(len(emitted), len(source_ids))
        self.assertEqual({p["sha256"] for p in emitted}, {_digest("合成分镜。"), _digest("循节拍继续！")})
        self.assertNotIn("合成分镜".encode("utf-8"), canonical(output))
        self.assertEqual((canonical(source), canonical(timing)), before)
        self.assertEqual(canonical(compile_episode(deepcopy(source), deepcopy(timing), 12)), canonical(output))

    def test_twelve_minute_reference_yields_280_cards_without_retiming(self):
        # 12-minute timed reference with no paid workers, renderer, or model required.
        source, timing = fixture(14, 10), clock(12 * 60 * 24)
        output = compile_episode(source, timing, 280)
        self.verify_episode(output, 12 * 60 * 24, 280, (168, 70, 42))
        self.assertEqual(sum(len(c["recipe"]["source_units"]) for c in output["cuts"]), 280)
        self.assertEqual(canonical(compile_episode(source, timing, 280)), canonical(output))
        with self.assertRaisesRegex(ValueError, "cannot supply"):
            compile_episode(source, clock(288), 280)

    def test_merges_prose_without_crossing_a_setup_or_losing_words(self):
        source = fixture(6, 2)
        output = compile_episode(source, clock(288), 12)
        emitted = [(c["recipe"]["scene_id"], p["unit_id"], p["part"]) for c in output["cuts"]
                   for p in c["recipe"]["source_units"]]
        original = [(scene["scene_id"], u["unit_id"], idx) for scene in source["scenes"]
                    for u in scene["units"] for idx in (1, 2)]
        self.assertEqual(emitted, original)
        self.assertTrue(any(len(c["recipe"]["source_units"]) > 1 for c in output["cuts"]))
        with self.assertRaisesRegex(ValueError, "camera setups"):
            compile_episode(source, clock(288), 5)

    def test_settei_uses_common_floor_and_follows_actual_height_and_depth(self):
        roster = {k: read_settei(k, v) for k, v in fixture(1, 1)["cast"].items()}
        actors = ("iris", "twin", "kai")
        common = lock_anchors(actors, "FS", [1280, 720], roster)
        reference = None
        depths = {"iris": 1000, "twin": 1120, "kai": 1240}
        oblique = lock_anchors(actors, "FS", [1280, 720], roster, depths)
        floor = set()
        for role in actors:
            same = common[role]
            crown, feet = (same["anchors_xy"][k][1] for k in ("crown", "feet"))
            floor.add(feet)
            self.assertLessEqual(abs(feet - crown - same["projected_height_px"]), 1)
            ratio = oblique[role]["projected_height_px"] * depths[role] / float(roster[role].height_cm)
            reference = ratio if reference is None else reference
            self.assertAlmostEqual(ratio, reference, places=4)
        self.assertEqual(len(floor), 1)
        self.assertGreater(common["kai"]["projected_height_px"], common["iris"]["projected_height_px"])
        self.assertIn("feet", lock_anchors(("iris",), "ECU", [1280, 720], roster)["iris"]["intentional_crop"])
        self.assertEqual(common, lock_anchors(actors, "FS", [1280, 720], roster))

    def test_calibration_and_drift_fail_closed(self):
        source = fixture(6, 1)
        source["cast"]["iris"]["landmarks"]["crown"] = [1270, 80]
        source["cast"]["iris"]["landmarks"]["feet"] = [40, 700]
        with self.assertRaisesRegex(ValueError, "drift"):
            compile_episode(source, clock(288), 12)
        source["cast"]["iris"].pop("landmarks")
        with self.assertRaisesRegex(ValueError, "landmarks"):
            compile_episode(source, clock(288), 12)

    def test_rounded_duration_and_invalid_section_without_mutating_wire(self):
        timing = clock(241)
        self.assertEqual(timing["duration_sec"], 10.041667)
        self.assertEqual(read_clock(timing).frames, 241)
        timing["section_markers"][1]["sec"] += .1
        with self.assertRaisesRegex(ValueError, "disagree"):
            read_clock(timing)
        timing = clock(288)
        timing["fps"] = True
        with self.assertRaisesRegex(ValueError, "24 fps"):
            read_clock(timing)

    def test_declared_mouth_layer_retake_changes_only_affected_cast_asset_keys(self):
        source, timing = fixture(6, 1), clock(288)
        edited = deepcopy(source)
        self.assertEqual(edited["cast"]["iris"]["body_sha256"], source["cast"]["iris"]["body_sha256"])
        edited["cast"]["iris"]["visual_bundle_sha256"] = _visual_bundle("iris", "retake")
        before = compile_episode(source, timing, 12)["cuts"]
        after = compile_episode(edited, timing, 12)["cuts"]
        for old, new in zip(before, after, strict=True):
            self.assertEqual(old["recipe"], new["recipe"])
            self.assertEqual(old["recipe"]["asset_binding"], "declared_visual_bundle_verify_before_render")
            for role, digest in old["assets"].items():
                if role == "iris":
                    self.assertNotEqual(digest, new["assets"][role])
                else:
                    self.assertEqual(digest, new["assets"][role])

    def test_user_cli_hardlink_publication_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve(strict=True)
            source, timing, output = [root / f"{name}.json" for name in ("episode", "clock", "universe")]
            source.write_bytes(canonical(fixture(6, 1)))
            timing.write_bytes(canonical(clock(288)))
            argv = [sys.executable, "-B", "-m", "bunko_core.novel_to_cuts", "--script", str(source),
                    "--timing", str(timing), "--out", str(output), "--count", "12"]
            run = subprocess.run(argv, cwd=SCRIPTS, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            first = output.read_bytes()
            self.verify_episode(json.loads(first), 288, 12, (7, 3, 2))
            run = subprocess.run(argv, cwd=SCRIPTS, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 2)
            self.assertEqual(output.read_bytes(), first)
            self.assertEqual({p.name for p in root.iterdir()}, {source.name, timing.name, output.name})


if __name__ == "__main__":
    unittest.main()

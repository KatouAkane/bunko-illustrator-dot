from __future__ import annotations

import copy
import io
import json
import socket
import subprocess
import zipfile
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from PIL import Image

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "bunko-illustrate" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import comfy_runner as cr  # noqa: E402
import dna_compiler as dc  # noqa: E402


def _make_sample_png_bytes(width: int = 160, height: int = 200, color: tuple[int, int, int] = (200, 180, 150)) -> bytes:
    im = Image.new("RGB", (width, height), color)
    # Add dark ink line and white margin for realistic downstream post-processing
    for x in range(width):
        for y in range(min(20, height)):
            im.putpixel((x, y), (248, 248, 246))
    for y in range(min(40, height), min(160, height)):
        im.putpixel((width // 2, y), (12, 12, 14))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class Rx9070XtMockComfyServer:
    """In-process Python mock of ComfyUI `:8188` mirroring rx9070xt-simulator.ts endpoints."""

    def __init__(self, *, enable_ipadapter: bool = True, step_delay_sec: float = 0.04) -> None:
        self.enable_ipadapter = enable_ipadapter
        self.step_delay_sec = step_delay_sec
        self.freeze_next_prompt = False
        self.lock = threading.Lock()
        self.active_count = 0
        self.max_concurrent_observed = 0
        self.prompt_calls = 0
        self.upload_calls = 0
        self.free_calls = 0
        self.interrupt_calls = 0
        self.submitted_prompts: list[dict[str, Any]] = []
        self.history: dict[str, Any] = {}
        self.outputs_bytes: dict[str, bytes] = {}
        self.running_ids: list[str] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def start(self) -> None:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, status: int, payload: Any) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path == "/system_stats":
                    self._send_json(
                        200,
                        {
                            "system": {"os": "nt", "ram_total": 34359738368},
                            "devices": [{"name": "AMD Radeon RX 9070 XT", "vram_total": 17094000000}],
                        },
                    )
                    return

                if parsed.path == "/object_info":
                    nodes: dict[str, Any] = {
                        "CheckpointLoaderSimple": {},
                        "UNETLoader": {},
                        "CLIPLoader": {},
                        "VAELoader": {},
                        "KSampler": {},
                        "VAEDecodeTiled": {},
                        "SaveImage": {},
                        "LoadImage": {},
                    }
                    if parent.enable_ipadapter:
                        nodes["IPAdapterUnifiedLoader"] = {}
                        nodes["IPAdapter"] = {}
                    self._send_json(200, nodes)
                    return

                if parsed.path == "/queue":
                    with parent.lock:
                        running = [[1, pid, {}, {}, []] for pid in parent.running_ids]
                    self._send_json(200, {"queue_running": running, "queue_pending": []})
                    return

                if parsed.path.startswith("/history/"):
                    pid = parsed.path.split("/history/", 1)[1]
                    with parent.lock:
                        entry = parent.history.get(pid)
                    self._send_json(200, {pid: entry} if entry else {})
                    return

                if parsed.path == "/view":
                    qs = parse_qs(parsed.query)
                    fname = qs.get("filename", [""])[0]
                    with parent.lock:
                        data = parent.outputs_bytes.get(fname)
                    if data is None:
                        self._send_json(404, {"error": "not found"})
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                self._send_json(404, {"error": "unknown route"})

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length > 0 else b""
                parsed = urlparse(self.path)

                if parsed.path == "/upload/image":
                    with parent.lock:
                        parent.upload_calls += 1
                    head = raw_body[:512].decode("latin1", errors="ignore")
                    fname = "uploaded_ref.png"
                    if 'filename="' in head:
                        fname = head.split('filename="', 1)[1].split('"', 1)[0]
                    self._send_json(200, {"name": fname, "subfolder": "bunko_refs", "type": "input"})
                    return

                if parsed.path == "/free":
                    with parent.lock:
                        parent.free_calls += 1
                    self.send_response(200)
                    self.end_headers()
                    return

                if parsed.path == "/interrupt":
                    with parent.lock:
                        parent.interrupt_calls += 1
                    self.send_response(200)
                    self.end_headers()
                    return

                if parsed.path == "/prompt":
                    payload = json.loads(raw_body.decode("utf-8"))
                    prompt_id = str(payload.get("prompt_id") or f"sim_{time.time_ns()}")
                    prompt_graph = payload["prompt"]

                    with parent.lock:
                        parent.prompt_calls += 1
                        parent.submitted_prompts.append(prompt_graph)
                        freeze = parent.freeze_next_prompt
                        parent.freeze_next_prompt = False
                        parent.running_ids.append(prompt_id)

                    def _worker() -> None:
                        with parent.lock:
                            parent.active_count += 1
                            parent.max_concurrent_observed = max(
                                parent.max_concurrent_observed, parent.active_count
                            )
                        try:
                            if freeze:
                                # Simulate ROCm HIP silent deadlock (never posts history completion)
                                return
                            time.sleep(parent.step_delay_sec)
                            out_name = f"{prompt_id}.png"
                            png_data = _make_sample_png_bytes()
                            with parent.lock:
                                parent.outputs_bytes[out_name] = png_data
                                parent.history[prompt_id] = {
                                    "status": {"status_str": "success", "completed": True},
                                    "outputs": {
                                        "99": {
                                            "images": [{"filename": out_name, "subfolder": "", "type": "output"}]
                                        }
                                    },
                                }
                                if prompt_id in parent.running_ids:
                                    parent.running_ids.remove(prompt_id)
                        finally:
                            with parent.lock:
                                parent.active_count -= 1

                    threading.Thread(target=_worker, daemon=True).start()
                    self._send_json(200, {"prompt_id": prompt_id, "number": parent.prompt_calls, "node_errors": {}})
                    return

                self._send_json(404, {"error": "unknown route"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()


def _find_unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestComfyRunnerOfflineSim(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base_dna = json.loads(
            (PLUGIN_ROOT / "schemas" / "visual_dna.example_book01.json").read_text(encoding="utf-8")
        )

    def test_online_reference_lock_face_dual_output_and_autopurge(self) -> None:
        mock = Rx9070XtMockComfyServer(enable_ipadapter=True)
        mock.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                ref_img = root / "hayakawa_ref.png"
                ref_img.write_bytes(_make_sample_png_bytes(128, 128))

                dna = copy.deepcopy(self.base_dna)
                dna["characters"][0]["locked_ref_image"] = str(ref_img)

                shot = dc.compile_shot_spec(
                    dna,
                    shot_id="vol01_ch01_shutter",
                    shot_type="insert",
                    character_ids=["hayakawa_sumino"],
                    prop_ids=["silver_halide_slr"],
                    scene="后仓台灯下护着银盐相机",
                    style_mode="dual",
                    ref_weight=0.74,
                )

                runner = cr.ComfyBunkoRunner(
                    comfy_url=mock.base_url,
                    poll_interval_sec=0.02,
                    seed_registry_path=root / "workflows" / "deadlocked_seeds.json",
                )
                res = runner.run_shot(
                    shot,
                    output_dir=root / "out",
                    workflow_dir=root / "workflows",
                    auto_postprocess=True,
                    halftone=True,
                )

                self.assertEqual(res.status, "completed")
                self.assertEqual(res.engine_used, "comfyui_online")
                self.assertTrue(res.vram_purged)
                self.assertEqual(mock.upload_calls, 1)
                self.assertEqual(mock.free_calls, 1)
                self.assertTrue(Path(res.raw_image_path).exists())
                self.assertTrue(Path(res.processed_outputs["color"]).exists())
                self.assertTrue(Path(res.processed_outputs["mono"]).exists())
                self.assertTrue(Path(res.scratch_recipe_path).exists())

                # Verify submitted ComfyUI graph used IPAdapter with weight 0.74 and locked VAEDecodeTiled 512/64
                submitted = mock.submitted_prompts[0]
                ipa_nodes = [n for n in submitted.values() if n["class_type"] == "IPAdapter"]
                self.assertEqual(len(ipa_nodes), 1)
                self.assertAlmostEqual(ipa_nodes[0]["inputs"]["weight"], 0.74, places=2)
                vae_nodes = [n for n in submitted.values() if n["class_type"] == "VAEDecodeTiled"]
                self.assertEqual(vae_nodes[0]["inputs"]["tile_size"], 512)
                self.assertEqual(vae_nodes[0]["inputs"]["overlap"], 64)
        finally:
            mock.stop()

    def test_serial_batch_concurrency_1_and_single_final_purge(self) -> None:
        mock = Rx9070XtMockComfyServer(enable_ipadapter=False)
        mock.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                shots = [
                    dc.compile_shot_spec(
                        self.base_dna,
                        shot_id=f"prop_{i}",
                        shot_type="prop_sheet",
                        prop_ids=["silver_halide_slr"],
                        style_mode="full_color",
                        engine="krea2",
                        seed=1000 + i,
                    )
                    for i in range(3)
                ]
                runner = cr.ComfyBunkoRunner(comfy_url=mock.base_url, poll_interval_sec=0.02)
                results = runner.run_batch(shots, output_dir=root / "out", workflow_dir=root / "wf")
                self.assertEqual(len(results), 3)
                self.assertEqual(mock.max_concurrent_observed, 1)
                self.assertEqual(mock.free_calls, 1)
                self.assertTrue(all(r.vram_purged for r in results))
        finally:
            mock.stop()

    def test_deadlock_watchdog_blacklists_seed_and_blocks_same_seed_requeue(self) -> None:
        mock = Rx9070XtMockComfyServer()
        mock.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                registry = root / "wf" / "deadlocked_seeds.json"
                shot = dc.compile_shot_spec(
                    self.base_dna,
                    shot_id="deadlock_probe",
                    shot_type="character_sheet",
                    character_ids=["serizawa_saku"],
                    style_mode="full_color",
                    seed=777123,
                )
                runner = cr.ComfyBunkoRunner(
                    comfy_url=mock.base_url,
                    deadlock_timeout_sec=0.25,
                    poll_interval_sec=0.04,
                    seed_registry_path=registry,
                )
                mock.freeze_next_prompt = True

                with self.assertRaises(cr.DeadlockTimeoutError) as ctx:
                    runner.run_shot(shot, output_dir=root / "out", workflow_dir=root / "wf")

                self.assertEqual(ctx.exception.deadlocked_seed, 777123)
                self.assertNotEqual(ctx.exception.recommended_seed, 777123)
                self.assertGreaterEqual(mock.interrupt_calls, 1)

                # Re-queuing the exact same deadlocked seed MUST be blocked immediately
                prev_calls = mock.prompt_calls
                with self.assertRaises(cr.DeadlockedSeedRequeueError):
                    runner.run_shot(shot, output_dir=root / "out", workflow_dir=root / "wf")
                self.assertEqual(mock.prompt_calls, prev_calls)

                # Retrying with recommended fresh seed succeeds
                safe_shot = copy.deepcopy(shot)
                safe_shot.seed = ctx.exception.recommended_seed
                ok_res = runner.run_shot(safe_shot, output_dir=root / "out", workflow_dir=root / "wf")
                self.assertEqual(ok_res.status, "completed")
        finally:
            mock.stop()


    def test_offline_comfyui_exports_review_first_l4_bundle(self) -> None:
        from bunko_core import prompt_compiler as dc, runner as cr
        closed_port = _find_unused_port()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shot = dc.compile_shot_spec(
                self.base_dna,
                shot_id="offline_cover_proto",
                shot_type="cover",
                character_ids=["hayakawa_sumino"],
                prop_ids=["silver_halide_slr"],
                style_mode="full_color",
                allow_unlocked_draft=True,
            )
            runner = cr.ComfyBunkoRunner(
                comfy_url=f"http://127.0.0.1:{closed_port}",
                probe_timeout_sec=0.4,
            )
            res = runner.run_shot(shot, output_dir=root / "out", workflow_dir=root / "wf")


            self.assertEqual(res.status, "offline_bundle")
            self.assertEqual(res.engine_used, "pure_comfy_colab_l4")
            self.assertTrue(res.scratch_recipe_path.endswith(".csrecipe.json"))
            recipe = json.loads(Path(res.scratch_recipe_path).read_bytes())
            self.assertEqual(recipe["format"], "comfy-scratch-recipe")
            self.assertEqual(recipe["schemaVersion"], 1)
            self.assertTrue(recipe["review_first"])
            self.assertEqual(recipe["workspace"]["gateMode"], "review_first")
            for bid in ("hat_1", "model_1", "prompt_pos_1", "prompt_neg_1", "latent_1", "sampler_1", "vae_1"):
                self.assertEqual(recipe["workspace"]["blocks"][bid]["arch"], "illustrious")
            with zipfile.ZipFile(res.colab_bundle_path) as archive:
                filename = Path(res.scratch_recipe_path).name
                self.assertEqual(set(archive.namelist()), {
                    "README.txt", "manifest.json", "run_comfy.py", "prompt.json", filename,
                })
                self.assertEqual(json.loads(archive.read(filename)), recipe)
                self.assertEqual(archive.read("prompt.json"), Path(res.comfy_prompt_path).read_bytes())
                manifest = json.loads(archive.read("manifest.json"))
                self.assertEqual(manifest["keepalive_seconds"], 900)
                self.assertEqual(manifest["result_poll_seconds"], 2)
                self.assertEqual(manifest["engine"], "comfyui")
                self.assertTrue(manifest["review_first"])
                self.assertIn("VAEDecodeTiled", manifest["required_nodes"])
                archive.extractall(root / "dry")
            dry_run = subprocess.run([sys.executable, "-B", str(root / "dry" / "run_comfy.py")],
                                     check=True, capture_output=True, timeout=10)
            self.assertEqual(json.loads(dry_run.stdout), manifest)

    def test_runner_refuses_unsafe_custom_graph_before_submit(self) -> None:
        mock = Rx9070XtMockComfyServer()
        mock.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                shot = dc.compile_shot_spec(
                    self.base_dna,
                    shot_id="unsafe_graph_check",
                    shot_type="character_sheet",
                    character_ids=["kakita_nao"],
                    style_mode="full_color",
                )
                unsafe_graph = dc.compile_comfy_workflow(shot)
                for node in unsafe_graph.values():
                    if node["class_type"] == "VAEDecodeTiled":
                        node["inputs"]["tile_size"] = 256
                runner = cr.ComfyBunkoRunner(comfy_url=mock.base_url)
                with self.assertRaises(dc.GuardrailBlockError):
                    runner.run_shot(
                        shot,
                        output_dir=root / "out",
                        workflow_dir=root / "wf",
                        custom_prompt_graph=unsafe_graph,
                    )
                self.assertEqual(mock.prompt_calls, 0)
        finally:
            mock.stop()


    def test_non_native_images_and_head_composites_blocked_before_compile(self) -> None:
        from bunko_core import prompt_compiler as dc
        for args in ({"engine": "nano_banana_3"}, {"engine": "Banana 3"},
                     {"engine": "agy_image_generator_fallback"},
                     {"scene": "humanoid.vrm"}, {"scene": "neck head-paste"}):
            with self.subTest(args=args), self.assertRaises(dc.GuardrailBlockError):
                dc.compile_shot_spec(self.base_dna, shot_id="redline", shot_type="cover",
                                     character_ids=["hayakawa_sumino"],
                                     allow_unlocked_draft=True, **args)


if __name__ == "__main__":
    unittest.main()

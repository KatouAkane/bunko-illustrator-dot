"""Serial Comfy runner with reference lock, timeout blacklist and fail-safe offline jobs."""
from __future__ import annotations

import argparse
import http.client
import json
import mimetypes
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .schema import CompiledShotSpec, GuardrailBlockError, REF_WEIGHT_DEFAULT
from .prompt_compiler import check_redlines, compile_shot_spec
from .recipe_compiler import compile_comfy_workflow, export_csrecipe, validate_rx9070xt_guardrails
from .halftone_lt import process_dual_mode
from .colab_l4_bootstrap import build_l4_bundle

DEFAULT_COMFY_URL = "http://127.0.0.1:8188"
DEFAULT_PROBE_TIMEOUT_SEC = 2.5
DEFAULT_DEADLOCK_TIMEOUT_SEC = 600.0  # 10 minutes per PROJECT_RULES.md §2.3
DEFAULT_POLL_INTERVAL_SEC = 0.5

_SERIAL_QUEUE_LOCK = threading.Lock()


class ComfyRunnerError(RuntimeError):
    """Base runtime error for ComfyUI job execution."""


class DeadlockedSeedRequeueError(ComfyRunnerError):
    """Raised when attempting to re-queue a seed previously flagged in a HIP deadlock."""


class DeadlockTimeoutError(ComfyRunnerError):
    """Raised when a job exceeds heartbeat timeout without completion (ROCm HIP silent deadlock)."""

    def __init__(self, message: str, *, deadlocked_seed: int, recommended_seed: int, prompt_id: str) -> None:
        super().__init__(message)
        self.deadlocked_seed = deadlocked_seed
        self.recommended_seed = recommended_seed
        self.prompt_id = prompt_id


@dataclass
class ComfyProbeResult:
    online: bool
    comfy_url: str
    system_stats: dict[str, Any] = field(default_factory=dict)
    available_nodes: set[str] = field(default_factory=set)
    error: str | None = None


@dataclass
class ShotRunResult:
    shot_id: str
    status: str  # "completed" | "offline_bundle" | "blocked" | "deadlock_timeout"
    engine_used: str  # "comfyui_online" | "pure_comfy_colab_l4"
    arch: str
    seed: int
    raw_image_path: str | None = None
    processed_outputs: dict[str, str] = field(default_factory=dict)
    scratch_recipe_path: str | None = None
    comfy_prompt_path: str | None = None
    colab_bundle_path: str | None = None
    prompt_id: str | None = None
    vram_purged: bool = False
    uploaded_ref_name: str | None = None
    warnings: list[str] = field(default_factory=list)


# =============================================================================
# Low-Level ComfyUI HTTP Helpers (Pure Stdlib)
# =============================================================================
class _NoForward(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ComfyRunnerError("Comfy redirects are disabled; use the exact endpoint")


def _open_comfy(req, *, timeout: float):
    endpoint = urllib.parse.urlsplit(req.full_url)
    if endpoint.username or endpoint.password or endpoint.fragment:
        raise ValueError("Do not put credentials in a Comfy URL")
    handlers = [_NoForward()]
    if endpoint.hostname in {"localhost", "127.0.0.1", "::1"}:
        if endpoint.scheme not in {"http", "https"}:
            raise ValueError("Invalid local Comfy URL")
        handlers.append(urllib.request.ProxyHandler({}))
    elif not endpoint.hostname or endpoint.scheme != "https":
        raise ValueError("Use a loopback or explicit HTTPS Comfy endpoint")
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 10.0,
) -> tuple[int, Any]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with _open_comfy(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        raw = resp.read()
        if not raw:
            return status, {}
        return status, json.loads(raw.decode("utf-8"))


def _http_bytes(url: str, *, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, method="GET")
    with _open_comfy(req, timeout=timeout) as resp:
        return resp.read()


def probe_comfy_server(
    comfy_url: str = DEFAULT_COMFY_URL,
    *,
    timeout: float = DEFAULT_PROBE_TIMEOUT_SEC,
) -> ComfyProbeResult:
    """Detect whether local ComfyUI `:8188` is reachable and inspect available nodes."""
    base = comfy_url.rstrip("/")
    try:
        status, stats = _http_json(f"{base}/system_stats", method="GET", timeout=timeout)
        if status != 200:
            return ComfyProbeResult(online=False, comfy_url=base, error=f"HTTP {status}")
    except Exception as exc:
        return ComfyProbeResult(online=False, comfy_url=base, error=str(exc))

    available_nodes: set[str] = set()
    try:
        ostatus, oinfo = _http_json(f"{base}/object_info", method="GET", timeout=max(timeout, 4.0))
        if ostatus == 200 and isinstance(oinfo, dict):
            available_nodes = set(oinfo.keys())
    except Exception:
        pass

    return ComfyProbeResult(
        online=True,
        comfy_url=base,
        system_stats=stats if isinstance(stats, dict) else {},
        available_nodes=available_nodes,
    )


def upload_reference_image(
    comfy_url: str,
    image_path: Path,
    *,
    subfolder: str = "bunko_refs",
    timeout: float = 20.0,
) -> str:
    """Upload a Step A locked reference image to ComfyUI `POST /upload/image`."""
    if not image_path.exists():
        raise FileNotFoundError(f"Locked reference image not found: {image_path}")

    boundary = f"----BunkoBoundary{uuid.uuid4().hex}"
    mime_type = mimetypes.guess_type(image_path.name)[0] or "image/png"
    file_bytes = image_path.read_bytes()

    parts: list[bytes] = []
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{image_path.name}"\r\n'
            f"Content-Type: {mime_type}\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="subfolder"\r\n\r\n'
            f"{subfolder}\r\n"
        ).encode("utf-8")
    )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="overwrite"\r\n\r\n'
            f"true\r\n"
        ).encode("utf-8")
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        f"{comfy_url.rstrip('/')}/upload/image",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with _open_comfy(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    name = str(data.get("name", image_path.name))
    sub = str(data.get("subfolder", "")).strip("/")
    return f"{sub}/{name}" if sub else name


def purge_comfy_vram(comfy_url: str, *, timeout: float = 10.0) -> bool:
    """Call `POST /free` to unload models and release RX 9070 XT 16G VRAM + system RAM."""
    try:
        status, _ = _http_json(
            f"{comfy_url.rstrip('/')}/free",
            method="POST",
            payload={"unload_models": True, "free_memory": True},
            timeout=timeout,
        )
        return 200 <= status < 300
    except Exception:
        return False


def interrupt_comfy(comfy_url: str, prompt_id: str | None = None, *, timeout: float = 5.0) -> bool:
    """Send best-effort `POST /interrupt` on deadlock watchdog trigger."""
    try:
        payload = {"prompt_id": prompt_id} if prompt_id else {}
        status, _ = _http_json(
            f"{comfy_url.rstrip('/')}/interrupt",
            method="POST",
            payload=payload,
            timeout=timeout,
        )
        return 200 <= status < 300
    except Exception:
        return False


# =============================================================================
# Deadlocked Seed Registry (Never Re-Queue a Deadlocked Seed!)
# =============================================================================
def _load_deadlocked_seeds(registry_path: Path | None) -> set[int]:
    if not registry_path or not registry_path.exists():
        return set()
    try:
        data = json.loads(registry_path.read_text(encoding="utf-8"))
        return {int(s) for s in data.get("deadlocked_seeds", [])}
    except Exception:
        return set()


def _record_deadlocked_seed(registry_path: Path | None, seed: int, shot_id: str) -> None:
    if not registry_path:
        return
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if registry_path.exists():
        try:
            existing = json.loads(registry_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    seeds = sorted({int(s) for s in existing.get("deadlocked_seeds", [])} | {int(seed)})
    events = list(existing.get("events", []))
    events.append({"seed": int(seed), "shot_id": shot_id, "recorded_at": time.time()})
    registry_path.write_text(
        json.dumps({"deadlocked_seeds": seeds, "events": events}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _next_safe_seed(bad_seed: int, forbidden: set[int]) -> int:
    candidate = (int(bad_seed) + 7919) % 2_147_483_647
    while candidate in forbidden or candidate == bad_seed:
        candidate = (candidate + 104729) % 2_147_483_647
    return candidate


# =============================================================================


def _muse_worker(free: bool = False) -> tuple[int, dict]:
    """Talk to the local GPU worker only. No proxy, redirects or credentials."""
    peer = http.client.HTTPConnection("127.0.0.1", 8019, timeout=.75)
    try:
        if free:
            peer.request("POST", "/v1/free", body=b"{}", headers={"Content-Type": "application/json"})
        else:
            peer.request("GET", "/health")
        response = peer.getresponse()
        try:
            if response.status != 200:
                return response.status, {}
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError("Muse health response exceeds size limit")
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("Unexpected Muse health response")
            return response.status, body
        finally:
            response.close()
    finally:
        peer.close()


def assert_local_vram_available(base: str, stats: dict) -> None:
    """Only an idle, compatible Muse worker may release its own models."""
    url = urllib.parse.urlsplit(base)
    if url.hostname not in {"localhost", "127.0.0.1", "::1"} or url.port != 8188:
        return
    devices = stats.get("devices", [])
    if not any(isinstance(d, dict) and type(d.get("vram_free")) in (int, float)
               and d["vram_free"] < 8 * 1024**3 for d in devices):
        return
    try:
        try:
            status, info = _muse_worker()
        except ConnectionRefusedError:
            return  # no local peer to coordinate with
        if status != 200 or info.get("free_if_idle") is not True:
            raise ComfyRunnerError("Under 8 GiB free; no verified idle-only worker. Retry later.")
        status, data = _muse_worker(free=True)
        if status == 409:
            raise ComfyRunnerError("Muse is busy; yield without submitting to Comfy")
        if status != 200 or data.get("freed") is not True:
            raise ComfyRunnerError("Worker did not confirm VRAM release; retry later")
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise ComfyRunnerError("Cannot verify Muse availability; retry later") from exc


class ComfyBunkoRunner:
    """Orchestrates ComfyUI `:8188` rendering with RX 9070 XT safety guarantees and offline fallback."""

    def __init__(
        self,
        *,
        comfy_url: str = DEFAULT_COMFY_URL,
        probe_timeout_sec: float = DEFAULT_PROBE_TIMEOUT_SEC,
        deadlock_timeout_sec: float = DEFAULT_DEADLOCK_TIMEOUT_SEC,
        poll_interval_sec: float = DEFAULT_POLL_INTERVAL_SEC,
        seed_registry_path: Path | None = None,
        auto_purge: bool = True,
    ) -> None:
        self.comfy_url = comfy_url.rstrip("/")
        self.probe_timeout_sec = probe_timeout_sec
        self.deadlock_timeout_sec = deadlock_timeout_sec
        self.poll_interval_sec = poll_interval_sec
        self.seed_registry_path = seed_registry_path
        self.auto_purge = auto_purge
        self.deadlocked_seeds: set[int] = _load_deadlocked_seeds(seed_registry_path)

    def _assert_seed_not_blacklisted(self, seed: int) -> None:
        if self.seed_registry_path:
            self.deadlocked_seeds |= _load_deadlocked_seeds(self.seed_registry_path)
        if int(seed) in self.deadlocked_seeds:
            alt = _next_safe_seed(seed, self.deadlocked_seeds)
            raise DeadlockedSeedRequeueError(
                f"Seed {seed} previously caused a ROCm HIP deadlock timeout and is permanently blacklisted. "
                f"Never re-queue the same seed; retry with alternate seed={alt}."
            )

    def run_shot(
        self,
        shot: CompiledShotSpec,
        *,
        output_dir: Path,
        workflow_dir: Path,
        force_fallback: bool = False,
        auto_postprocess: bool = False,
        halftone: bool = True,
        purge_after: bool | None = None,
        ref_base_dir: Path | None = None,
        custom_prompt_graph: dict[str, dict[str, Any]] | None = None,
    ) -> ShotRunResult:
        """Validate before upload or submission. An unavailable server never changes engines."""
        self._assert_seed_not_blacklisted(shot.seed)
        check_redlines(shot.arch, shot.positive_prompt, shot.prompt_b, *shot.locked_ref_images)
        if not shot.shot_id.replace("-", "_").replace("_", "a").isalnum():
            raise ValueError("Invalid file ID")
        if shot.local_style_only and urllib.parse.urlsplit(self.comfy_url).hostname not in {
                "127.0.0.1", "::1", "localhost"}:
            raise ValueError("External styles may only be used with local ComfyUI")
        if custom_prompt_graph is not None:
            checks = validate_rx9070xt_guardrails(custom_prompt_graph, arch=shot.arch, tier=shot.tier)
            if any(item.severity == "BLOCK" for item in checks):
                raise GuardrailBlockError(checks)
        output_dir.mkdir(parents=True, exist_ok=True)
        workflow_dir.mkdir(parents=True, exist_ok=True)
        probe = None if force_fallback else probe_comfy_server(self.comfy_url, timeout=self.probe_timeout_sec)
        if probe is None or not probe.online:
            paths = build_l4_bundle(shot, workflow_dir, custom_prompt_graph)
            return ShotRunResult(
                shot_id=shot.shot_id, status="offline_bundle", engine_used="pure_comfy_colab_l4",
                arch=shot.arch, seed=shot.seed, **paths, warnings=list(shot.warnings),
            )

        should_purge = self.auto_purge if purge_after is None else purge_after

        # Strictly serialize all ComfyUI submissions (concurrency = 1)
        with _SERIAL_QUEUE_LOCK:
            assert_local_vram_available(self.comfy_url, probe.system_stats)
            uploaded_ref_name: str | None = None
            if shot.locked_ref_images:
                raw_ref = Path(shot.locked_ref_images[0])
                if not raw_ref.is_absolute() and ref_base_dir is not None:
                    raw_ref = ref_base_dir / raw_ref
                if raw_ref.exists():
                    uploaded_ref_name = upload_reference_image(self.comfy_url, raw_ref)

            if custom_prompt_graph is not None:
                prompt_graph = custom_prompt_graph
            else:
                prompt_graph = compile_comfy_workflow(
                    shot,
                    uploaded_ref_name=uploaded_ref_name,
                    available_nodes=probe.available_nodes or None,
                )

            # Always co-export DSH Comfy-Scratch safe recipe alongside ComfyUI prompt graph
            recipe = export_csrecipe(
                shot,
                inpaint_source_image=f"{shot.shot_id}_raw.png",
            )
            recipe_path = workflow_dir / f"{shot.shot_id}.csrecipe.json"
            recipe_path.write_text(json.dumps(recipe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            comfy_prompt_path = workflow_dir / f"{shot.shot_id}_comfy_prompt.json"
            comfy_prompt_path.write_text(
                json.dumps(prompt_graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )

            client_id = f"bunko_{uuid.uuid4().hex[:12]}"
            prompt_id = f"bunko_{shot.shot_id}_{uuid.uuid4().hex[:8]}"
            purged = False

            try:
                _, submit_resp = _http_json(
                    f"{self.comfy_url}/prompt",
                    method="POST",
                    payload={"prompt": prompt_graph, "prompt_id": prompt_id, "client_id": client_id},
                    timeout=15.0,
                )
                prompt_id = str(submit_resp.get("prompt_id", prompt_id))

                # Poll history + queue with strict heartbeat watchdog (10-minute default)
                last_heartbeat = time.monotonic()
                last_queue_signature: str | None = None
                history_entry: dict[str, Any] | None = None

                while True:
                    _, hist_data = _http_json(
                        f"{self.comfy_url}/history/{urllib.parse.quote(prompt_id)}",
                        method="GET",
                        timeout=10.0,
                    )
                    if isinstance(hist_data, dict) and prompt_id in hist_data:
                        history_entry = hist_data[prompt_id]
                        break

                    # Check queue heartbeat progression
                    try:
                        _, q_data = _http_json(f"{self.comfy_url}/queue", method="GET", timeout=5.0)
                        q_sig = json.dumps(q_data, sort_keys=True)
                        if last_queue_signature is not None and q_sig != last_queue_signature:
                            last_heartbeat = time.monotonic()
                        last_queue_signature = q_sig
                    except Exception:
                        pass

                    if time.monotonic() - last_heartbeat > self.deadlock_timeout_sec:
                        self.deadlocked_seeds.add(int(shot.seed))
                        _record_deadlocked_seed(self.seed_registry_path, shot.seed, shot.shot_id)
                        interrupt_comfy(self.comfy_url, prompt_id)
                        rec_seed = _next_safe_seed(shot.seed, self.deadlocked_seeds)
                        raise DeadlockTimeoutError(
                            f"ComfyUI job '{prompt_id}' exceeded {self.deadlock_timeout_sec}s heartbeat timeout "
                            f"(suspected RX 9070 XT ROCm HIP silent deadlock). Seed {shot.seed} blacklisted; "
                            f"retry with seed={rec_seed}.",
                            deadlocked_seed=shot.seed,
                            recommended_seed=rec_seed,
                            prompt_id=prompt_id,
                        )
                    time.sleep(self.poll_interval_sec)

                # Extract first saved output image
                outputs_map = history_entry.get("outputs", {}) if isinstance(history_entry, dict) else {}
                downloaded_path: Path | None = None
                for node_out in outputs_map.values():
                    if not isinstance(node_out, dict):
                        continue
                    imgs = node_out.get("images", [])
                    if imgs and isinstance(imgs, list):
                        first_img = imgs[0]
                        qs = urllib.parse.urlencode(
                            {
                                "filename": first_img["filename"],
                                "subfolder": first_img.get("subfolder", ""),
                                "type": first_img.get("type", "output"),
                            }
                        )
                        img_bytes = _http_bytes(f"{self.comfy_url}/view?{qs}", timeout=30.0)
                        downloaded_path = output_dir / f"{shot.shot_id}_raw.png"
                        downloaded_path.write_bytes(img_bytes)
                        break

                if downloaded_path is None:
                    status_info = history_entry.get("status", {}) if isinstance(history_entry, dict) else {}
                    raise ComfyRunnerError(
                        f"ComfyUI prompt '{prompt_id}' finished with no output images (status={status_info})"
                    )

                processed_outputs: dict[str, str] = {}
                if auto_postprocess:
                    pp = process_dual_mode(
                        downloaded_path,
                        output_dir / shot.shot_id,
                        style_mode=shot.style_mode,
                        halftone=halftone,
                    )
                    processed_outputs = pp["outputs"]

            finally:
                if should_purge:
                    purged = purge_comfy_vram(self.comfy_url)

            return ShotRunResult(
                shot_id=shot.shot_id,
                status="completed",
                engine_used="comfyui_online",
                arch=shot.arch,
                seed=shot.seed,
                raw_image_path=str(downloaded_path),
                processed_outputs=processed_outputs,
                scratch_recipe_path=str(recipe_path),
                comfy_prompt_path=str(comfy_prompt_path),
                prompt_id=prompt_id,
                vram_purged=purged,
                uploaded_ref_name=uploaded_ref_name,
                warnings=list(shot.warnings),
            )

    def run_batch(
        self,
        shots: list[CompiledShotSpec],
        *,
        output_dir: Path,
        workflow_dir: Path,
        force_fallback: bool = False,
        auto_postprocess: bool = False,
        halftone: bool = True,
        ref_base_dir: Path | None = None,
    ) -> list[ShotRunResult]:
        """Run a batch strictly serially (`concurrency = 1`) and call Auto-Purge `/free` once batch ends."""
        results: list[ShotRunResult] = []
        any_online = False
        try:
            for shot in shots:
                res = self.run_shot(
                    shot,
                    output_dir=output_dir,
                    workflow_dir=workflow_dir,
                    force_fallback=force_fallback,
                    auto_postprocess=auto_postprocess,
                    halftone=halftone,
                    purge_after=False,
                    ref_base_dir=ref_base_dir,
                )
                if res.engine_used == "comfyui_online":
                    any_online = True
                results.append(res)
        finally:
            if any_online and self.auto_purge:
                purged = purge_comfy_vram(self.comfy_url)
                for res in results:
                    if res.engine_used == "comfyui_online":
                        res.vram_purged = purged
        return results


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Bunko Illustrator Dual-Engine ComfyUI Runner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_probe = sub.add_parser("probe", help="Probe local ComfyUI server status")
    p_probe.add_argument("--comfy-url", default=DEFAULT_COMFY_URL)

    p_run = sub.add_parser("run", help="Compile & run a shot on ComfyUI :8188 or export a local Comfy / L4 bundle")
    p_run.add_argument("--dna", type=Path, required=True)
    p_run.add_argument("--shot-id", required=True)
    p_run.add_argument("--shot-type", default="insert", choices=["character_sheet", "prop_sheet", "cover", "frontispiece", "insert"])
    p_run.add_argument("--characters", nargs="*", default=[])
    p_run.add_argument("--outfit", default=None)
    p_run.add_argument("--expression", default=None)
    p_run.add_argument("--props", nargs="*", default=[])
    p_run.add_argument("--scene", default="")
    p_run.add_argument("--style-mode", default="bunko_mono", choices=["bunko_mono", "full_color", "dual"])
    p_run.add_argument("--engine", default="auto", choices=["auto", "illustrious", "krea2", "noobai"])
    p_run.add_argument("--tier", default="balanced_864p", choices=["safe_720p", "balanced_864p", "high_1080p"])
    p_run.add_argument("--style-lib", type=Path)
    p_run.add_argument("--style-id")
    p_run.add_argument("--seed", type=int, default=None)
    p_run.add_argument("--ref-weight", type=float, default=REF_WEIGHT_DEFAULT)
    p_run.add_argument("--allow-unlocked-draft", action="store_true")
    p_run.add_argument("--comfy-url", default=DEFAULT_COMFY_URL)
    p_run.add_argument("--offline", "--force-fallback", dest="force_fallback", action="store_true",
                       help="Build a review-first bundle; do not probe or submit")
    p_run.add_argument("--auto-postprocess", action="store_true")
    p_run.add_argument("--no-halftone", action="store_true")
    p_run.add_argument("--output-dir", type=Path, required=True)
    p_run.add_argument("--workflow-dir", type=Path, default=None)

    args = parser.parse_args(argv)

    if args.cmd == "probe":
        res = probe_comfy_server(args.comfy_url)
        print(
            json.dumps(
                {
                    "online": res.online,
                    "comfy_url": res.comfy_url,
                    "node_count": len(res.available_nodes),
                    "has_ipadapter": "IPAdapterUnifiedLoader" in res.available_nodes,
                    "error": res.error,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if res.online else 2

    if args.cmd == "run":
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
            engine=args.engine,
            style_lib=args.style_lib, style_id=args.style_id,
            tier=args.tier,
            seed=args.seed,
            ref_weight=args.ref_weight,
            allow_unlocked_draft=args.allow_unlocked_draft,
        )
        wf_dir = args.workflow_dir or (args.output_dir.parent / "workflows")
        runner = ComfyBunkoRunner(
            comfy_url=args.comfy_url,
            seed_registry_path=wf_dir / "deadlocked_seeds.json",
        )
        result = runner.run_shot(
            shot,
            output_dir=args.output_dir,
            workflow_dir=wf_dir,
            force_fallback=args.force_fallback,
            auto_postprocess=args.auto_postprocess,
            halftone=not args.no_halftone,
            ref_base_dir=args.dna.resolve().parent.parent,
        )
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())

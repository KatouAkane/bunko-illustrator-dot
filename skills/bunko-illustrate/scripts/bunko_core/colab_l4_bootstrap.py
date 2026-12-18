"""Create a portable L4 job locally. No network, credentials, notebook or GPU on import."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import uuid
import zipfile
from pathlib import Path

from .recipe_compiler import compile_comfy_workflow, export_csrecipe, validate_rx9070xt_guardrails
from .schema import CompiledShotSpec, GuardrailBlockError

KEEPALIVE_SECONDS = 15 * 60
RESULT_POLL_SECONDS = 2

# Executed only by an operator, after reviewing the bundle, in a provisioned
# Comfy environment. Heartbeats are limited to the submitted job, not idle sessions.
RUN_JOB = r'''"""Run a reviewed, local L4 bundle beside an existing ComfyUI instance."""
import argparse
import ast
import contextlib
import hashlib
import socket
import subprocess
import sys
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def patch_ppm(source: str) -> str:
    """Only the reviewed dynamic-input Schema registration. Never execute plugin source here."""
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or getattr(node.func, "attr", "") != "Schema":
            continue
        constants = {k.arg: k.value.value for k in node.keywords if isinstance(k.value, ast.Constant)}
        if constants.get("category") != "advanced/model" or constants.get("node_id") != "AttentionCouplePPM":
            continue
        if any(k.arg == "accept_all_inputs" for k in node.keywords):
            if constants.get("accept_all_inputs") is True:
                return source
            raise ValueError("Review the installed PPM input policy")
        found.append(node)
    if len(found) != 1:
        raise ValueError("Unrecognized PPM schema; review the installed revision manually")
    node = found[0]
    # Preserve original formatting, comments and source map. AST columns are byte offsets.
    binary = source.encode("utf-8")
    offset = sum(map(len, binary.splitlines(keepends=True)[:node.func.end_lineno - 1]))
    offset += node.func.end_col_offset
    if binary[offset:offset+1] != b"(":
        raise ValueError("Unexpected PPM schema syntax; patch manually")
    cut = offset + 1
    patched = (binary[:cut] + b"accept_all_inputs=True, " + binary[cut:]).decode("utf-8")
    compile(patched, "attention_couple_ppm.py", "exec")
    return patched


@contextlib.contextmanager
def local_runtime(root: Path, apply_ppm: bool):
    """Launch an operator-provisioned installation on loopback for this job only."""
    root = root.resolve(strict=True)
    main = root / "main.py"
    if not main.is_file() or main.is_symlink():
        raise ValueError("Expected a reviewed local ComfyUI checkout")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8188))  # do not take over a running service
    ppm = root / "custom_nodes/ComfyUI-ppm/src/nodes_ppm/attention_couple_ppm.py"
    backup = None
    process = None
    try:
        if apply_ppm:
            if ppm.resolve(strict=True) != ppm:
                raise ValueError("PPM module must be local and not symlinked")
            original = ppm.read_bytes()
            revised = patch_ppm(original.decode("utf-8")).encode("utf-8")
            if original != revised:
                saved = ppm.with_suffix(".py.bunko-backup")
                with saved.open("xb") as f:
                    f.write(original)
                backup = saved
                ppm.write_bytes(revised)
        process = subprocess.Popen([sys.executable, "-B", str(main), "--listen", "127.0.0.1",
                                    "--port", "8188", "--bf16-vae"], cwd=root)
        deadline = time.monotonic() + 120
        while process.poll() is None:
            try:
                with socket.create_connection(("127.0.0.1", 8188), timeout=1):
                    break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Local Comfy did not start within 120s")
                time.sleep(1)
        if process.poll() is not None:
            raise RuntimeError("Local Comfy exited; check the environment and installed nodes")
        yield
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if backup:
            if ppm.read_bytes() == revised:
                backup.replace(ppm)
            else:
                raise RuntimeError(f"PPM changed independently; retained {backup} for manual review")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Redirect blocked; supply the exact Comfy URL")


def execute(base, submit=False, launch_local=None, apply_ppm=False):
    parsed = urllib.parse.urlsplit(base)
    if not ((parsed.scheme == "https" and parsed.hostname) or (
            parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"})):
        raise ValueError("Use local Comfy or an explicit HTTPS endpoint")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("No credentials, fragments or query parameters in the URL")
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    payload = (ROOT / "prompt.json").read_bytes()
    if hashlib.sha256(payload).hexdigest() != manifest["graph_sha256"]:
        raise ValueError("Graph changed; regenerate this bundle")
    graph = json.loads(payload)
    if not submit:
        print(json.dumps(manifest, indent=2, ensure_ascii=False))
        return

    if apply_ppm and (not launch_local or "AttentionCouplePPM" not in manifest["required_nodes"]):
        raise ValueError("--patch-ppm requires a local launch with regional conditioning")
    if launch_local and base.rstrip("/") != "http://127.0.0.1:8188":
        raise ValueError("Use the default loopback address with --launch-local")
    with (local_runtime(launch_local, apply_ppm) if launch_local else contextlib.nullcontext()):
        run_graph(base, graph, manifest)


def run_graph(base, graph, manifest):
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))

    def request(endpoint, data=None, binary=False):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(base.rstrip("/")+endpoint, data=body,
                                     headers={"Content-Type": "application/json"})
        with opener.open(req, timeout=30) as response:
            body = response.read()
        return body if binary else json.loads(body or b"{}")

    info = request("/object_info")
    missing = set(manifest["required_nodes"]) - info.keys()
    if missing:
        raise RuntimeError(f"Missing Comfy nodes: {sorted(missing)}")
    for node in graph.values():
        spec = info[node["class_type"]].get("input", {}).get("required", {})
        for field, value in node["inputs"].items():
            options = spec.get(field, [])
            if isinstance(value, str) and options and isinstance(options[0], list) and value not in options[0]:
                raise ValueError(f"Missing or incompatible {field}: {value}")
    token = request("/prompt", {"prompt": graph})["prompt_id"]
    start = time.monotonic()
    heartbeat = start + manifest["keepalive_seconds"]
    while True:
        entry = request("/history/" + urllib.parse.quote(token, safe="")).get(token)
        if entry is not None:
            break
        now = time.monotonic()
        if now - start > 3600:
            raise TimeoutError(f"Check job {token}; do not blindly resubmit")
        if now >= heartbeat:
            print("Active Comfy job", token, request("/queue").get("queue_running") is not None)
            heartbeat = now + manifest["keepalive_seconds"]
        time.sleep(manifest["result_poll_seconds"])
    saved = []
    for output in entry.get("outputs", {}).values():
        for image in output.get("images", []):
            if image.get("type", "output") != "output":
                continue
            query = urllib.parse.urlencode({k: image.get(k, "") for k in ("filename", "type", "subfolder")})
            blob = request("/view?"+query, binary=True)
            if not blob.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Expected a lossless PNG from SaveImage")
            dest = ROOT / f"result-{len(saved)+1}.png"
            with dest.open("xb") as stream:
                stream.write(blob)
            saved.append(dest.name)
    if not saved:
        raise RuntimeError(f"Comfy did not produce an image for {token}")
    print("Saved", saved)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--comfy-url", default="http://127.0.0.1:8188")
    parser.add_argument("--submit", action="store_true", help="Submit AFTER review")
    parser.add_argument("--launch-local", type=Path, help="Launch a reviewed, provisioned ComfyUI checkout")
    parser.add_argument("--patch-ppm", action="store_true", help="Temporarily enable reviewed PPM dynamic inputs")
    args = parser.parse_args()
    execute(args.comfy_url, args.submit, args.launch_local, args.patch_ppm)
'''


def _json(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def build_l4_bundle(shot: CompiledShotSpec, workflow_dir: Path, graph: dict | None = None) -> dict:
    if shot.local_style_only:
        raise ValueError("An external style mount cannot be packaged for cloud execution")
    if not re.fullmatch(r"[\w-]{1,128}", shot.shot_id):
        raise ValueError("Unsafe shot ID")
    graph = compile_comfy_workflow(shot) if graph is None else graph
    diags = validate_rx9070xt_guardrails(graph, arch=shot.arch, tier=shot.tier)
    if any(d.severity == "BLOCK" for d in diags):
        raise GuardrailBlockError(diags)
    payload = _json(graph)
    recipe = _json(export_csrecipe(shot))
    names = {n["class_type"] for n in graph.values()}
    media = sorted({n["inputs"]["image"] for n in graph.values()
                    if n["class_type"] in {"LoadImage", "LoadImageMask"}})
    if any("/" in item or "\\" in item or ":" in item for item in media):
        raise ValueError("Use local input basenames, not private paths")
    manifest = {
        "format": "bunko-colab-l4-v1", "shot_id": shot.shot_id,
        "review_first": True, "engine": "comfyui", "accelerator": "L4",
        "keepalive_seconds": KEEPALIVE_SECONDS, "result_poll_seconds": RESULT_POLL_SECONDS,
        "required_nodes": sorted(names), "required_input_images": media,
        "graph_sha256": hashlib.sha256(payload).hexdigest(),
        "required_models": sorted({val for node in graph.values() for key, val in node["inputs"].items()
                                    if key in {"ckpt_name", "unet_name", "vae_name", "clip_name",
                                               "ipadapter_file", "control_net_name", "lora_name"}}),
    }
    if "AttentionCouplePPM" in names:
        manifest["regional_preflight"] = "Check REST dynamic cond_i / mask_i support (accept_all_inputs=True)"
    paths = {"scratch_recipe_path": workflow_dir / f"{shot.shot_id}.csrecipe.json",
             "comfy_prompt_path": workflow_dir / f"{shot.shot_id}_comfy_prompt.json",
             "colab_bundle_path": workflow_dir / f"{shot.shot_id}.colab-l4.zip"}
    workflow_dir.mkdir(parents=True, exist_ok=True)
    notes = ("Review manifest.json and prompt.json first. Supply the listed models, nodes and input "
             "basenames in a provisioned ComfyUI instance. No private references are bundled.\n"
             "Unzip and run python -B run_comfy.py to inspect, then add --submit to execute. "
             "On L4 with dependencies and model files already prepared, use:\n"
             "python -B run_comfy.py --submit --launch-local /content/ComfyUI\n"
             "Use --patch-ppm only after inspecting the indicated PPM schema and backup. "
             "It is opt-in, local-only, and automatically restored after this job. "
             "No package installs, model downloads, external tunnels or idle-session actions.\n"
             "An optional --comfy-url https://... streams results to this machine. "
             "Polling every two seconds does not guarantee two-second network latency.\n")
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", notes)
        archive.writestr("manifest.json", _json(manifest))
        archive.writestr("prompt.json", payload)
        archive.writestr(paths["scratch_recipe_path"].name, recipe)
        archive.writestr("run_comfy.py", RUN_JOB)
    payloads = {
        "scratch_recipe_path": recipe,
        "comfy_prompt_path": payload,
        "colab_bundle_path": zip_buf.getvalue(),
    }
    token = uuid.uuid4().hex[:10]
    staged: list[tuple[Path, Path]] = []
    try:
        for key, raw in payloads.items():
            dest = paths[key]
            tmp = dest.with_name(f".{dest.name}.{token}.tmp")
            tmp.write_bytes(raw)
            staged.append((tmp, dest))
        for tmp, dest in staged:
            os.replace(tmp, dest)
    finally:
        for tmp, _ in staged:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    return {k: str(v) for k, v in paths.items()}

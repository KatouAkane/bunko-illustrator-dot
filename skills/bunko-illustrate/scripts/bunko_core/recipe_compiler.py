"""Build Comfy API graphs and review-first Comfy Scratch recipes."""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import PureWindowsPath
from typing import Any

from .prompt_compiler import check_redlines
from .schema import (
    ILLUSTRIOUS_DEFAULT_CFG, ILLUSTRIOUS_DEFAULT_CKPT, ILLUSTRIOUS_DEFAULT_SAMPLER,
    ILLUSTRIOUS_DEFAULT_SCHEDULER, ILLUSTRIOUS_DEFAULT_STEPS, INPAINT_NODE_CLASSES,
    KREA2_DEFAULT_CLIP, KREA2_DEFAULT_SAMPLER, KREA2_DEFAULT_SCHEDULER,
    KREA2_DEFAULT_STEPS, KREA2_DEFAULT_UNET, KREA2_DEFAULT_VAE,
    KREA2_LARGE_MASK_RATIO_THRESHOLD, KREA2_LOCKED_CFG, LATENT_UPSCALE_NODE_CLASSES,
    RX9070XT_LOCKED_BATCH_SIZE, RX9070XT_LOCKED_VAE_OVERLAP, RX9070XT_LOCKED_VAE_TILE_SIZE,
    RX9070XT_LOCKED_VAE_TEMPORAL_OVERLAP, RX9070XT_LOCKED_VAE_TEMPORAL_SIZE,
    SAMPLER_NODE_CLASSES, BunkoCompilerError, CompiledShotSpec, GuardrailBlockError,
    GuardrailDiagnostic,
)

NOOBAI_VPRED = "NoobAI-XL-Vpred-1.0.safetensors"
NOOB_IPA = "noobIPAMARK1_mark1.safetensors"
BIG_G = "CLIP-ViT-bigG-14-laion2B-39B-b160k.safetensors"


def _image_name(source: str) -> str:
    """The portable block references a local basename, never a private filesystem path."""
    path = PureWindowsPath(source)
    if (not path.name or ":" in path.name or any(ord(c) < 32 for c in path.name)
            or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}):
        raise BunkoCompilerError("Provide a local input image name")
    return path.name


def _validate_native(graph, samplers, arch):
    errors = []
    def block(code, message, key=None):
        errors.append(GuardrailDiagnostic(code, "BLOCK", key, message, "重新编译纯 Comfy 配方"))
    try:
        check_redlines(arch, json.dumps(graph, ensure_ascii=False))
    except GuardrailBlockError as exc:
        errors.extend(exc.diagnostics)
    if arch not in ("illustrious", "krea2", "noobai"):
        block("E_ARCH", "未知图像引擎")
    nodes = [n for n in graph.values() if isinstance(n, dict)]
    kinds = {n.get("class_type") for n in nodes}
    text = json.dumps(graph, ensure_ascii=False).lower()
    vpred = arch == "noobai" or bool(re.search(r"v[ _-]?pred(?:iction)?", text))
    if vpred:
        if "DifferentialDiffusion" in kinds or "ConditioningCombine" in kinds:
            block("E_VPRED_FREEZE", "V-Pred 禁止差分去噪及简单并联条件")
        if "IPAdapterUnifiedLoader" in kinds or "noobai_watercolor_anime_style" in text:
            block("E_VPRED_ADAPTER", "不能混用照片参考或 EPS 水彩权重")
        for key, sampler in samplers:
            try:
                amount = float(sampler.get("denoise", 1.0))
            except (ValueError, TypeError):
                amount = -1
            if not math.isfinite(amount) or amount < .20 or amount > 1:
                block("E_VPRED_GLAZE", "禁止极低去噪罩染或无效强度", key)
    return errors


def validate_rx9070xt_guardrails(
    prompt_graph: dict[str, dict[str, Any]],
    *,
    arch: str,
    tier: str = "balanced_864p",
    has_inpaint_mask: bool = False,
    mask_area_ratio: float | None = None,
) -> list[GuardrailDiagnostic]:
    """Static post-compilation invariant check enforcing all RX 9070 XT 16G redlines."""
    diagnostics: list[GuardrailDiagnostic] = []
    if not isinstance(prompt_graph, dict) or not prompt_graph:
        diagnostics.append(
            GuardrailDiagnostic(
                code="E_EMPTY_PROMPT_GRAPH",
                severity="BLOCK",
                node_id=None,
                message_zh="工作流节点图为空，禁止提交 ComfyUI。",
                remediation_zh="请通过 compile_comfy_workflow 重新编译完整节点图。",
            )
        )
        return diagnostics

    sampler_nodes: list[tuple[str, dict[str, Any]]] = []
    vae_tiled_count = 0
    has_illustrious_loader = False
    has_krea2_loader = False
    detected_inpaint = has_inpaint_mask

    for node_id, node in prompt_graph.items():
        if not isinstance(node, dict):
            continue
        cls_type = str(node.get("class_type", "")).strip()
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}

        # Arch loader tracking
        if cls_type == "CheckpointLoaderSimple":
            has_illustrious_loader = True
        elif cls_type in ("UNETLoader", "UnetLoaderGGUF"):
            has_krea2_loader = True

        # Redline 1: VAEDecodeTiled strictly locked to tile_size=512, overlap=64
        if cls_type == "VAEDecode":
            diagnostics.append(
                GuardrailDiagnostic(
                    code="E_RX9070_VAE_TILE_UNSAFE",
                    severity="BLOCK",
                    node_id=node_id,
                    message_zh="检测到裸 VAEDecode（非 Tiled），RX 9070 XT 16G 易发生显存峰值溢出与 HIP 死锁。",
                    remediation_zh="替换为 VAEDecodeTiled 并锁死 tile_size=512, overlap=64。",
                )
            )
        elif cls_type == "VAEDecodeTiled":
            vae_tiled_count += 1
            tile_size = inputs.get("tile_size")
            overlap = inputs.get("overlap")
            if tile_size != RX9070XT_LOCKED_VAE_TILE_SIZE or overlap != RX9070XT_LOCKED_VAE_OVERLAP:
                diagnostics.append(
                    GuardrailDiagnostic(
                        code="E_RX9070_VAE_TILE_UNSAFE",
                        severity="BLOCK",
                        node_id=node_id,
                        message_zh=(
                            f"红线 1 拦截：VAEDecodeTiled 参数不安全（tile_size={tile_size}, overlap={overlap}），"
                            f"严禁低于 512 或偏离 512/64 以防 ROCm HIP 静默死锁。"
                        ),
                        remediation_zh="将 tile_size 锁死为 512、overlap 锁死为 64。",
                    )
                )

        # Redline 2: Track samplers & block LatentUpscale
        if cls_type in SAMPLER_NODE_CLASSES:
            sampler_nodes.append((node_id, inputs))
        if cls_type in LATENT_UPSCALE_NODE_CLASSES:
            diagnostics.append(
                GuardrailDiagnostic(
                    code="E_RX9070_IMPLICIT_SECOND_SAMPLER",
                    severity="BLOCK",
                    node_id=node_id,
                    message_zh=f"红线 2 拦截：检测到潜空间放大节点 {cls_type}，禁止隐式二遍潜空间采样。",
                    remediation_zh="改用纯像素放大节点 ImageScaleBy 或 ImageUpscaleWithModel。",
                )
            )

        # Redline 4: Strict batch_size = 1
        if cls_type == "EmptyLatentImage":
            batch_size = inputs.get("batch_size")
            if batch_size != RX9070XT_LOCKED_BATCH_SIZE:
                diagnostics.append(
                    GuardrailDiagnostic(
                        code="E_RX9070_BATCH_SIZE_UNSAFE",
                        severity="BLOCK",
                        node_id=node_id,
                        message_zh=f"串行显存红线拦截：EmptyLatentImage batch_size={batch_size}，必须锁死为 1。",
                        remediation_zh="设置 batch_size=1 并按串行队列逐张出图。",
                    )
                )

        if cls_type in INPAINT_NODE_CLASSES:
            detected_inpaint = True

    if has_illustrious_loader and has_krea2_loader:
        diagnostics.append(
            GuardrailDiagnostic(
                code="E_ARCH_SLOT_MISMATCH",
                severity="BLOCK",
                node_id=None,
                message_zh="跨架构混插拦截：同时包含 Illustrious CheckpointLoaderSimple 与 Krea 2 UNETLoader。",
                remediation_zh="拆分工作流，严禁在同一节点图中混用两种底座架构。",
            )
        )

    if len(sampler_nodes) > 1:
        diagnostics.append(
            GuardrailDiagnostic(
                code="E_RX9070_IMPLICIT_SECOND_SAMPLER",
                severity="BLOCK",
                node_id=sampler_nodes[1][0],
                message_zh=(
                    f"红线 2 拦截：检测到 {len(sampler_nodes)} 个采样器节点（默认严禁隐式串联第二 KSampler）。"
                ),
                remediation_zh="保留单遍 KSampler，放大统一走纯像素 ImageScaleBy / ImageUpscaleWithModel。",
            )
        )

    if sampler_nodes and vae_tiled_count == 0:
        diagnostics.append(
            GuardrailDiagnostic(
                code="E_RX9070_VAE_TILE_UNSAFE",
                severity="BLOCK",
                node_id=None,
                message_zh="红线 1 拦截：存在 KSampler 但缺失安全解码节点 VAEDecodeTiled (512/64)。",
                remediation_zh="添加 VAEDecodeTiled(tile_size=512, overlap=64)。",
            )
        )

    # Redline 3: Krea 2 Turbo cfg = 1.0 hard lock
    if arch == "krea2":
        for node_id, inputs in sampler_nodes:
            raw_cfg = inputs.get("cfg")
            try:
                cfg_val = float(raw_cfg)
            except (TypeError, ValueError):
                cfg_val = -1.0
            if not math.isfinite(cfg_val) or abs(cfg_val - KREA2_LOCKED_CFG) > 1e-6:
                is_large_mask = detected_inpaint and (
                    mask_area_ratio is None or mask_area_ratio >= KREA2_LARGE_MASK_RATIO_THRESHOLD
                )
                code = "E_KREA2_CFG_LARGE_MASK_DEADLOCK" if is_large_mask else "E_KREA2_CFG_LOCKED"
                diagnostics.append(
                    GuardrailDiagnostic(
                        code=code,
                        severity="BLOCK",
                        node_id=node_id,
                        message_zh=(
                            f"红线 3 拦截：Krea 2 Turbo 采样器 cfg={raw_cfg}，必须锁死 cfg=1.0"
                            + ("（大遮罩重绘必发死锁）" if is_large_mask else "")
                            + "。"
                        ),
                        remediation_zh="将 KSampler.cfg 锁死为 1.0 并使用 ConditioningZeroOut。",
                    )
                )

    diagnostics.extend(_validate_native(prompt_graph, sampler_nodes, arch))
    return diagnostics


def compile_comfy_workflow(
    shot: CompiledShotSpec,
    *,
    ckpt_name: str = ILLUSTRIOUS_DEFAULT_CKPT,
    unet_name: str = KREA2_DEFAULT_UNET,
    clip_name: str = KREA2_DEFAULT_CLIP,
    vae_name: str = KREA2_DEFAULT_VAE,
    steps: int | None = None,
    cfg: float | None = None,
    sampler_name: str | None = None,
    scheduler: str | None = None,
    lora_chain: list[dict[str, Any]] | None = None,
    uploaded_ref_name: str | None = None,
    ref_mode: str = "auto",  # auto | ipadapter | img2img_ref | none
    available_nodes: set[str] | None = None,
    upscale_method: str = "lanczos",
    upscale_model_name: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Compile a CompiledShotSpec into an RX 9070 XT guardrail-verified ComfyUI POST /prompt graph."""
    check_redlines(shot.arch, shot.positive_prompt, shot.prompt_b, *shot.regional_prompts)
    if shot.v_prediction:
        ckpt_name = NOOBAI_VPRED
    graph: dict[str, dict[str, Any]] = {}
    next_id = 1

    def emit(class_type: str, inputs: dict[str, Any]) -> str:
        nonlocal next_id
        nid = str(next_id)
        next_id += 1
        graph[nid] = {"class_type": class_type, "inputs": inputs}
        return nid

    # 1. Base model loader
    if shot.arch == "krea2":
        unet_id = emit("UNETLoader", {"unet_name": unet_name, "weight_dtype": "fp8_e4m3fn"})
        clip_id = emit("CLIPLoader", {"clip_name": clip_name, "type": "qwen_image"})
        vae_id = emit("VAELoader", {"vae_name": vae_name})
        model_ref: list[Any] = [unet_id, 0]
        clip_ref: list[Any] = [clip_id, 0]
        vae_ref: list[Any] = [vae_id, 0]
    else:
        ckpt_id = emit("CheckpointLoaderSimple", {"ckpt_name": ckpt_name})
        model_ref = [ckpt_id, 0]
        clip_ref = [ckpt_id, 1]
        vae_ref = [ckpt_id, 2]
        if shot.v_prediction:
            model_ref = [emit("ModelSamplingDiscrete", {"model": model_ref,
                               "sampling": "v_prediction", "zsnr": True}), 0]

    # 2. Optional LoRA chain
    for lora in lora_chain or []:
        lname = str(lora.get("lora_name", "")).strip()
        if not lname:
            continue
        lora_id = emit(
            "LoraLoader",
            {
                "model": list(model_ref),
                "clip": list(clip_ref),
                "lora_name": lname,
                "strength_model": float(lora.get("strength_model", 0.75)),
                "strength_clip": float(lora.get("strength_clip", 0.75)),
            },
        )
        model_ref = [lora_id, 0]
        clip_ref = [lora_id, 1]

    # 3. Reference lock-face attachment (Step B)
    active_ref_name = uploaded_ref_name or (
        _image_name(shot.locked_ref_images[0]) if shot.locked_ref_images else None
    )
    resolved_ref_mode = ref_mode
    if resolved_ref_mode == "auto":
        if not active_ref_name:
            resolved_ref_mode = "none"
        elif available_nodes is not None and "IPAdapterUnifiedLoader" in available_nodes and "IPAdapter" in available_nodes:
            resolved_ref_mode = "ipadapter"
        elif available_nodes is None and shot.arch == "illustrious":
            resolved_ref_mode = "ipadapter"
        else:
            resolved_ref_mode = "img2img_ref"

    initial_latent_ref: list[Any] | None = None
    denoise_val = 1.0

    if active_ref_name and shot.v_prediction and ref_mode != "none":
        ipa = emit("IPAdapterModelLoader", {"ipadapter_file": NOOB_IPA})
        vision = emit("CLIPVisionLoader", {"clip_name": BIG_G})
        ref = emit("LoadImage", {"image": active_ref_name})
        model_ref = [emit("IPAdapterAdvanced", {
            "model": model_ref, "ipadapter": [ipa, 0], "clip_vision": [vision, 0],
            "image": [ref, 0], "weight": shot.ref_weight, "weight_type": "linear",
            "start_at": 0.0, "end_at": .85, "combine_embeds": "concat", "embeds_scaling": "V only",
        }), 0]
    elif active_ref_name and resolved_ref_mode == "ipadapter" and shot.arch == "illustrious":
        ref_load_id = emit("LoadImage", {"image": active_ref_name})
        ipa_loader_id = emit(
            "IPAdapterUnifiedLoader",
            {"model": list(model_ref), "preset": "PLUS FACE (portraits)"},
        )
        ipa_apply_id = emit(
            "IPAdapter",
            {
                "model": [ipa_loader_id, 0],
                "ipadapter": [ipa_loader_id, 1],
                "image": [ref_load_id, 0],
                "weight": round(float(shot.ref_weight), 3),
                "start_at": 0.0,
                "end_at": 0.85,
                "weight_type": "standard",
            },
        )
        model_ref = [ipa_apply_id, 0]
    elif active_ref_name and resolved_ref_mode == "img2img_ref":
        ref_load_id = emit("LoadImage", {"image": active_ref_name})
        scale_id = emit(
            "ImageScale",
            {
                "image": [ref_load_id, 0],
                "upscale_method": "lanczos",
                "width": shot.width,
                "height": shot.height,
                "crop": "center",
            },
        )
        enc_id = emit("VAEEncode", {"pixels": [scale_id, 0], "vae": list(vae_ref)})
        initial_latent_ref = [enc_id, 0]
        # Map lock weight [0.65, 0.80] -> gentle reference denoise [0.64, 0.71]
        denoise_val = round(max(0.55, min(0.80, 1.0 - float(shot.ref_weight) * 0.45)), 3)

    # 4. Conditioning
    pos_id = emit("CLIPTextEncode", {"text": shot.positive_prompt, "clip": list(clip_ref)})
    pos_ref: list[Any] = [pos_id, 0]
    if shot.prompt_b:
        second = emit("CLIPTextEncode", {"text": shot.prompt_b, "clip": clip_ref})
        pos_ref = [emit("ConditioningConcat", {"conditioning_to": pos_ref,
                                              "conditioning_from": [second, 0]}), 0]
    if shot.regional_prompts:
        count = len(shot.regional_prompts)
        if count not in (2, 3):
            raise BunkoCompilerError("Only 2–3 character regions are supported")
        background = emit("SolidMask", {"value": 0., "width": shot.width, "height": shot.height})
        regions = {"model": model_ref, "base_weight": .35}
        for i, prompt in enumerate(shot.regional_prompts, start=1):
            x0, x1 = (i-1)*shot.width//count, i*shot.width//count
            stripe = emit("SolidMask", {"value": 1., "width": x1-x0, "height": shot.height})
            mask = emit("MaskComposite", {"destination": [background, 0], "source": [stripe, 0],
                                          "x": x0, "y": 0, "operation": "add"})
            text = emit("CLIPTextEncode", {"clip": clip_ref, "text": prompt})
            regions[f"cond_{i}"] = [text, 0]
            regions[f"mask_{i}"] = [mask, 0]
        model_ref = [emit("AttentionCouplePPM", regions), 0]

    resolved_cfg = (
        KREA2_LOCKED_CFG
        if cfg is None and shot.arch == "krea2"
        else (ILLUSTRIOUS_DEFAULT_CFG if cfg is None else float(cfg))
    )
    if shot.arch == "krea2" and abs(resolved_cfg - KREA2_LOCKED_CFG) <= 1e-6:
        zero_id = emit("ConditioningZeroOut", {"conditioning": list(pos_ref)})
        neg_ref: list[Any] = [zero_id, 0]
    else:
        neg_id = emit("CLIPTextEncode", {"text": shot.negative_prompt, "clip": list(clip_ref)})
        neg_ref = [neg_id, 0]

    # 5. Latent canvas (strict batch_size = 1)
    if initial_latent_ref is None:
        latent_id = emit(
            "EmptyLatentImage",
            {
                "width": shot.width,
                "height": shot.height,
                "batch_size": RX9070XT_LOCKED_BATCH_SIZE,
            },
        )
        initial_latent_ref = [latent_id, 0]

    # 6. Single-pass KSampler
    resolved_steps = (
        KREA2_DEFAULT_STEPS
        if steps is None and shot.arch == "krea2"
        else (ILLUSTRIOUS_DEFAULT_STEPS if steps is None else int(steps))
    )
    resolved_sampler = sampler_name or (
        KREA2_DEFAULT_SAMPLER if shot.arch == "krea2" else ILLUSTRIOUS_DEFAULT_SAMPLER
    )
    resolved_scheduler = scheduler or (
        KREA2_DEFAULT_SCHEDULER if shot.arch == "krea2" else ILLUSTRIOUS_DEFAULT_SCHEDULER
    )

    sampler_id = emit(
        "KSampler",
        {
            "model": list(model_ref),
            "seed": int(shot.seed),
            "steps": resolved_steps,
            "cfg": resolved_cfg,
            "sampler_name": resolved_sampler,
            "scheduler": resolved_scheduler,
            "positive": list(pos_ref),
            "negative": list(neg_ref),
            "latent_image": list(initial_latent_ref),
            "denoise": denoise_val,
        },
    )

    # 7. Hard-locked VAEDecodeTiled (512 / 64)
    decode_id = emit(
        "VAEDecodeTiled",
        {
            "samples": [sampler_id, 0],
            "vae": list(vae_ref),
            "tile_size": RX9070XT_LOCKED_VAE_TILE_SIZE,
            "overlap": RX9070XT_LOCKED_VAE_OVERLAP,
            "temporal_size": RX9070XT_LOCKED_VAE_TEMPORAL_SIZE,
            "temporal_overlap": RX9070XT_LOCKED_VAE_TEMPORAL_OVERLAP,
        },
    )
    image_ref: list[Any] = [decode_id, 0]

    # 8. Optional pure pixel/line upscale (zero second KSampler)
    if upscale_model_name:
        up_loader_id = emit("UpscaleModelLoader", {"model_name": upscale_model_name})
        up_apply_id = emit(
            "ImageUpscaleWithModel",
            {"upscale_model": [up_loader_id, 0], "image": list(image_ref)},
        )
        image_ref = [up_apply_id, 0]
    elif shot.upscale_factor > 1.001:
        scale_up_id = emit(
            "ImageScaleBy",
            {
                "image": list(image_ref),
                "upscale_method": upscale_method,
                "scale_by": round(float(shot.upscale_factor), 3),
            },
        )
        image_ref = [scale_up_id, 0]

    # 9. SaveImage
    safe_prefix = re.sub(r"[^a-zA-Z0-9_-]", "_", f"Bunko_{shot.book_id}_{shot.shot_id}")
    emit("SaveImage", {"images": list(image_ref), "filename_prefix": safe_prefix})

    # Mandatory Stage-2 Post-Check
    diags = validate_rx9070xt_guardrails(graph, arch=shot.arch, tier=shot.tier)
    if any(d.severity == "BLOCK" for d in diags):
        raise GuardrailBlockError(diags)

    return graph


# =============================================================================
# DSH `Comfy 积木工坊` Safe Recipe Exporter (`ScratchWorkspaceAst` v1)
# =============================================================================
def export_comfy_scratch_recipe(
    shot: CompiledShotSpec,
    *,
    ckpt_name: str = ILLUSTRIOUS_DEFAULT_CKPT,
    unet_name: str = KREA2_DEFAULT_UNET,
    clip_name: str = KREA2_DEFAULT_CLIP,
    vae_name: str = KREA2_DEFAULT_VAE,
    inpaint_source_image: str | None = None,
) -> dict[str, Any]:
    """Export a schema-exact DSH `Comfy 积木工坊` ScratchWorkspaceAst v1 JSON recipe.

    Dropping this `.json` into DSH Comfy-Scratch passes `isScratchWorkspaceRecord` directly
    and provides a detached (or wired) `image_load_inpaint_mask` block ready for local Inpaint.
    """
    check_redlines(shot.arch, shot.positive_prompt, shot.prompt_b, *shot.regional_prompts)
    if shot.arch not in ("illustrious", "krea2"):
        raise BunkoCompilerError("Unknown recipe architecture")
    if shot.v_prediction:
        ckpt_name = NOOBAI_VPRED
    is_krea = shot.arch == "krea2"
    scratch_arch = "krea2" if is_krea else "illustrious"
    preset_id = (
        "break_dimension_cinema_lighting" if is_krea else "delicate_brush_anime_wallpaper"
    )
    steps = KREA2_DEFAULT_STEPS if is_krea else ILLUSTRIOUS_DEFAULT_STEPS
    cfg = KREA2_LOCKED_CFG if is_krea else ILLUSTRIOUS_DEFAULT_CFG
    sampler_name = KREA2_DEFAULT_SAMPLER if is_krea else ILLUSTRIOUS_DEFAULT_SAMPLER
    scheduler = KREA2_DEFAULT_SCHEDULER if is_krea else ILLUSTRIOUS_DEFAULT_SCHEDULER
    use_upscale = shot.upscale_factor > 1.001

    blocks: dict[str, dict[str, Any]] = {
        "hat_1": {
            "id": "hat_1",
            "kind": "hat_workflow_entry",
            "category": "preset_hat",
            "arch": scratch_arch,
            "params": {
                "tier": shot.tier,
                "gateMode": "review_first",
                "seed": int(shot.seed),
                "presetId": preset_id,
            },
            "inputs": {},
            "nextId": "model_1",
        },
        "model_1": (
            {
                "id": "model_1",
                "kind": "model_krea2_loader",
                "category": "model",
                "arch": "krea2",
                "params": {
                    "unetName": unet_name,
                    "weightDtype": "fp8_e4m3fn",
                    "clipName": clip_name,
                    "clipType": "qwen_image",
                    "vaeName": vae_name,
                },
                "inputs": {},
                "nextId": "lora_1",
            }
            if is_krea
            else {
                "id": "model_1",
                "kind": "model_illustrious_loader",
                "category": "model",
                "arch": "illustrious",
                "params": {
                    "ckptName": ckpt_name,
                    **({"sampling": "v_prediction", "zsnr": True} if shot.v_prediction else {}),
                    "externalVaeName": "",
                },
                "inputs": {},
                "nextId": "lora_1",
            }
        ),
        "lora_1": {
            "id": "lora_1",
            "kind": "lora_stack_item",
            "category": "lora",
            "arch": scratch_arch,
            "params": {
                "loraName": "",
                "strengthModel": 0.75,
                "strengthClip": 0.75,
                "triggerWords": [],
                "autoInjectTriggers": True,
            },
            "inputs": {"model_in": "model_1"},
            "nextId": "prompt_pos_1",
        },
        "prompt_pos_1": {
            "id": "prompt_pos_1",
            "kind": "prompt_positive",
            "category": "conditioning",
            "arch": scratch_arch,
            "params": {
                "text": shot.positive_prompt,
                **({"text2": shot.prompt_b} if shot.prompt_b else {}),
                "tags": [] if is_krea or shot.v_prediction else list(shot.positive_tags[:18]),
                "autoQualityPrefix": not (is_krea or shot.v_prediction),
            },
            "inputs": {},
            "nextId": "latent_1" if is_krea else "prompt_neg_1",
        },
    }

    if not is_krea:
        blocks["prompt_neg_1"] = {
            "id": "prompt_neg_1",
            "kind": "prompt_negative",
            "category": "conditioning",
            "arch": "illustrious",
            "params": {
                "text": shot.negative_prompt,
                "tags": list(shot.negative_tags[:12]),
                "autoSafetyBaseline": True,
            },
            "inputs": {},
            "nextId": "latent_1",
        }

    blocks["latent_1"] = {
        "id": "latent_1",
        "kind": "latent_canvas_size",
        "category": "sampler",
        "arch": scratch_arch,
        "params": {
            "width": shot.width,
            "height": shot.height,
            "batchSize": RX9070XT_LOCKED_BATCH_SIZE,
            "followHardwareTier": False,
        },
        "inputs": {},
        "nextId": "sampler_1",
    }

    sampler_inputs: dict[str, str] = {
        "model_in": "model_1",
        "positive_in": "prompt_pos_1",
        "latent_in": "latent_1",
    }
    if not is_krea:
        sampler_inputs["negative_in"] = "prompt_neg_1"

    blocks["sampler_1"] = {
        "id": "sampler_1",
        "kind": "sampler_single_pass",
        "category": "sampler",
        "arch": scratch_arch,
        "params": {
            "steps": steps,
            "cfg": cfg,
            "cfgExpertUnlocked": False,
            "samplerName": sampler_name,
            "scheduler": scheduler,
            "denoise": 1.0,
            "seed": int(shot.seed),
        },
        "inputs": sampler_inputs,
        "nextId": "vae_1",
    }

    blocks["vae_1"] = {
        "id": "vae_1",
        "kind": "vae_unified_codec",
        "category": "vae",
        "arch": scratch_arch,
        "params": {
            "mode": "decode_tiled",
            "tileSize": RX9070XT_LOCKED_VAE_TILE_SIZE,
            "overlap": RX9070XT_LOCKED_VAE_OVERLAP,
            "temporalSize": RX9070XT_LOCKED_VAE_TEMPORAL_SIZE,
            "temporalOverlap": RX9070XT_LOCKED_VAE_TEMPORAL_OVERLAP,
            "locked512x64": True,
        },
        "inputs": {
            "vae_in": "model_1",
            "latent_in": "sampler_1",
        },
        "nextId": "upscale_1" if use_upscale else "output_1",
    }

    if use_upscale:
        blocks["upscale_1"] = {
            "id": "upscale_1",
            "kind": "image_pixel_upscale",
            "category": "image_io",
            "arch": "universal",
            "params": {
                "mode": "scale_by",
                "upscaleMethod": "lanczos",
                "scaleBy": round(float(shot.upscale_factor), 3),
                "upscaleModelName": "4x-UltraSharp.safetensors" if is_krea else "4x-AnimeSharp.safetensors",
            },
            "inputs": {"image_in": "vae_1"},
            "nextId": "output_1",
        }

    blocks["output_1"] = {
        "id": "output_1",
        "kind": "image_output_stage",
        "category": "image_io",
        "arch": "universal",
        "params": {
            "filenamePrefix": re.sub(r"[^a-zA-Z0-9_-]", "_", f"Bunko_{shot.book_id}_{shot.shot_id}"),
            "autoPurgeAfterSave": True,
        },
        "inputs": {"image_in": "upscale_1" if use_upscale else "vae_1"},
    }

    # Include ready-to-snap Inpaint dock block in detachedRootIds so dragging into DSH
    # Comfy-Scratch allows 1-click transition to hand-painted local Inpaint without tripping
    # mask-measurement guardrails on clean txt2img import.
    detached_roots: list[str] = ["inpaint_dock_1"]
    blocks["inpaint_dock_1"] = {
        "id": "inpaint_dock_1",
        "kind": "image_load_inpaint_mask",
        "category": "image_io",
        "arch": "universal",
        "params": {
            "imagePath": _image_name(inpaint_source_image or f"{shot.shot_id}.png"),
            "maskPath": "",
            "maskAreaRatio": 0.0,
        },
        "inputs": {},
    }

    return {
        "schemaVersion": 1,
        "workspaceId": re.sub(r"[^a-zA-Z0-9_-]", "_", f"bunko_{shot.book_id}_{shot.shot_id}"),
        "title": f"潮路文库 · {shot.shot_id} ({shot.shot_type}/{shot.style_mode})",
        "gateMode": "review_first",
        "rootHatId": "hat_1",
        "blocks": blocks,
        "detachedRootIds": detached_roots,
        "updatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }



def export_csrecipe(shot: CompiledShotSpec, **kwargs: Any) -> dict:
    """Wrap the legacy workspace in the v1 file format; never include local source paths."""
    workspace = export_comfy_scratch_recipe(shot, **kwargs)
    blocks = workspace["blocks"]
    model = blocks["model_1"]
    summary = "单遍安全配方，提交前请复核节点与参考图"
    if shot.v_prediction:
        # Omit empty LoRA hardware for V-Pred; never imply EPS compatibility.
        model["nextId"] = "prompt_pos_1"
        del blocks["lora_1"]
        if shot.locked_ref_images:
            blocks["reference_1"] = {
                "id": "reference_1", "kind": "reference_character_lock",
                "category": "lora", "arch": "illustrious", "inputs": {"model_in": "model_1"},
                "params": {"engineMode": "ipadapter_plus", "ipadapterFile": NOOB_IPA,
                           "imagePath": _image_name(shot.locked_ref_images[0]),
                           "clipVisionName": BIG_G, "weight": shot.ref_weight,
                           "startAt": 0., "endAt": .85, "weightMode": "face_and_style"},
                "nextId": "prompt_pos_1",
            }
            model["nextId"] = "reference_1"
            # This block emits LORA_CHAIN, never MODEL_PIPE. The compiler applies active
            # locks internally; the sampler MUST retain the typed model_1 input.
        if shot.regional_prompts:
            count = len(shot.regional_prompts)
            if count not in (2, 3):
                raise BunkoCompilerError("Only 2–3 character regions are supported")
            # Never attach a ConditioningCombine-producing block to a V-Pred sampler.
            # Keep the arrangement for review; only prompt.json runs spatial masks.
            labels = ("left", "right") if count == 2 else ("left", "center", "right")
            positions = [f"on the {side}: {txt}" for side, txt in zip(labels, shot.regional_prompts)]
            blocks["prompt_pos_1"]["params"]["text2"] = ", ".join([shot.prompt_b, *positions]).strip(", ")
            summary += "；便携配方仅保留方位提示，实际区域遮罩请使用配套 Comfy 提示图"
            params = {"layoutMode": "_".join(labels), "overlapFeatherPx": 64}
            for i, txt in enumerate(shot.regional_prompts, 1):
                params.update({f"region{i}Prompt": txt, f"region{i}Strength": 1.})
            blocks["layout_notes"] = {
                "id": "layout_notes", "kind": "regional_multi_subject", "category": "conditioning",
                "arch": "universal", "params": params, "inputs": {}, "disabled": True,
            }
            workspace["detachedRootIds"].append("layout_notes")
    result = {
        "format": "comfy-scratch-recipe", "schemaVersion": 1, "review_first": True,
        "metadata": {
            "recipeId": workspace["workspaceId"], "titleZh": workspace["title"],
            "summaryZh": summary,
            "exportedAt": workspace["updatedAt"], "pluginVersion": "0.3.2",
            "arch": shot.arch, "recommendedTier": shot.tier,
        },
        "dependencies": {
            "requiredModelPacks": [],
            "requiredCustomNodes": ["comfyui_ipadapter_plus"] if "reference_1" in blocks else [],
            "referencedLoras": [],
        },
        "workspace": workspace, "macros": [],
    }
    if len(json.dumps(result, ensure_ascii=False, indent=2).encode()) >= 512 * 1024:
        raise BunkoCompilerError("Recipe exceeds the import size limit")
    return result

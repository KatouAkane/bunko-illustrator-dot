---
name: bunko-illustrate
description: 日本轻小说原画设定（Character & Prop Sheets）、黑白网点/全彩双模插画与文库装帧全链路引擎。支持从小说 bible 编译冻结 visual_dna.json、动态双语 Danbooru 词库编译、RX 9070 XT 16G 防死锁工作流编译与 Comfy 积木工坊安全配方导出、ComfyUI :8188 Reference 锁脸渲染与离线纯 Comfy 配方及 L4 任务包、日轻黑白网点与双模后处理、云端 ai-toolkit LoRA 训练集打包，以及增量回写 publish_volXX.json 联动 volume_publisher.py 生成精装插图版 EPUB 3.0。
---

# Bunko Illustrate · 潮路文库原画与双模插画工作流

所有核心计算、词库编译、红线拦截、网点后处理与 EPUB 织入均由 `scripts/` 下的 **0-Token 确定性 Python 引擎**完成，严禁手算工作流 JSON 节点或硬改 `publish_volXX.json`。

## 路径定位

脚本目录（相对于本技能目录）：
- `scripts/dna_compiler.py` — Visual DNA 编译/校验、动态双语 Danbooru 词库、RX 9070 XT 工作流编译器、DSH 积木配方导出器、Step C LoRA 训练集打包器
- `scripts/comfy_runner.py` — `:8188` 探测、Reference 锁脸上传与串行队列调度、10 分钟死锁 Watchdog、Auto-Purge `/free` 与离线 `.csrecipe.json`、`*_comfy_prompt.json`、`.colab-l4.zip` 导出
- `scripts/mono_halftone.py` — `bunko_mono` / `full_color` / `dual` 三模渲染后处理（高反差 + 白底净化 + 45° 漫画网点）与 Pillow 矢量字卡排印
- `scripts/epub_weaver.py` — 锚点句核验、资产归档、增量回写 `publish_volXX.json` 与一键联动 `volume_publisher.py release & verify`
- `scripts/sync_comfy_scratch_assets.py --comfy-scratch-dir <本地仓库路径>` — 仅解析 TypeScript 字面量，不运行外部代码；也可设 `COMFY_SCRATCH_DIR`。

---

## 标准四步流水线

### Step 0｜原画先行：编译并冻结 `visual_dna.json`

1. 若目标书目尚无 `projects/<book>/bible/visual_dna.json`，从 `world_and_hooks.md` 与 `voiceprints.md` 引导编译：
   ```powershell
   python scripts/dna_compiler.py bootstrap --book-dir "projects/sample-book" --out "projects/sample-book/bible/visual_dna.json"
   ```
2. 校验已冻结的 `visual_dna.json`（检查身份 Tag、HEX 色板、服装槽位、器物锚点与禁文字负向词）：
   ```powershell
   python scripts/dna_compiler.py validate --dna "projects/sample-book/bible/visual_dna.json"
   ```

### 可选｜互通单个角色，不导出整本书

从技能根目录执行。输出必须是新文件；校验通过后再决定是否替换原有 DNA。

```powershell
python scripts/dna_compiler.py ingest-card --dna visual_dna.json --card iris.character-card.json --out next.json
python scripts/dna_compiler.py export-card --dna next.json --character iris --out public.character-card.json --public-only
```

对外只用 `--public-only`。省略该开关会附加本书单角色的完整记录，仅供私有回写。`--style-lib <local.json> --style-id <id>` 只读加载本地素材；使用外部库时不要上传配方、工作流或图片，禁止远程执行和 L4 打包。

### Step A｜角色三视图原画卡 & 器物设定图（锁脸前置）

1. 编译角色设定卡工作流 + 导出 DSH `Comfy 积木工坊` 安全配方 `.csrecipe.json`：
   ```powershell
   python scripts/dna_compiler.py compile-shot `
     --dna "projects/sample-book/bible/visual_dna.json" `
     --shot-id "char_heroine_sheet" `
     --shot-type character_sheet `
     --characters hayakawa_sumino `
     --outfit summer_uniform `
     --style-mode full_color `
     --out-dir "projects/sample-book/assets/illust/workflows"
   ```
2. `:8188` 在线时使用 Comfy；离线时只导出可审阅配方、原生提示图和 L4 包，不会生成图片。先检查清单和依赖，解压后执行 `python -B run_comfy.py` 仅预览。确认模型、节点与本地输入图齐全后，在已配置的 Comfy 环境加 `--submit` 提交。每 2 秒轮询结果，15 分钟心跳仅限活跃任务，不启动公网隧道。
   ```powershell
   python scripts/comfy_runner.py run `
     --dna "projects/sample-book/bible/visual_dna.json" `
     --shot-id "char_heroine_sheet" `
     --shot-type character_sheet `
     --characters hayakawa_sumino `
     --outfit summer_uniform `
     --style-mode full_color `
     --output-dir "projects/sample-book/assets/illust/vol01" `
     --workflow-dir "projects/sample-book/assets/illust/workflows"
   ```
3. 使用 Pillow 矢量排印叠加角色中文名、身份、HEX 配色条（严禁让扩散模型画汉字）：
   ```powershell
   python scripts/mono_halftone.py char-card `
     --input "raw_sheet.png" `
     --dna "projects/sample-book/bible/visual_dna.json" `
     --character hayakawa_sumino `
     --outfit summer_uniform `
     --output "char_heroine_sheet_card.jpg"
   ```
4. 派发只读 `research` 子智能体（默认指定 `Model="pro"`，避免继承宿主 `Carbon` 3× 扣额）视觉验收五官、手指与三视图一致性；确认通过后，将原画路径写入 `visual_dna.json` 对应角色的 `locked_ref_image`。

### Step B｜锁脸出图（封面 / 口绘 / 章中双模插画）与后处理

1. 封面、口绘与正文插图须先锁定参考图（`--ref-weight 0.65` 至 `0.80`）。v2 角色默认 NoobAI V-Pred，可显式选 `--engine noobai`；纯器物可用 `--engine krea2`，CFG 固定 1.0。多人配方的 `text2` 仅辅助定位，分区积木默认断开；实际遮罩请在安装兼容 AttentionCouplePPM 的私有环境运行原生图。
   ```powershell
   python scripts/comfy_runner.py run `
     --dna "projects/sample-book/bible/visual_dna.json" `
     --shot-id "vol01_ch01_shutter" `
     --shot-type insert `
     --characters hayakawa_sumino serizawa_saku `
     --outfit summer_uniform `
     --props silver_halide_slr shioji_backroom_desk `
     --scene "暖黄台灯下护着银盐相机的微距特写" `
     --style-mode dual `
     --ref-weight 0.72 `
     --output-dir "projects/sample-book/assets/illust/vol01"
   ```
2. 对单张原图执行日轻黑白网点 / 全彩 / 双模一鱼两吃后处理：
   ```powershell
   python scripts/mono_halftone.py process `
     --input "vol01_ch01_shutter_raw.png" `
     --style-mode dual `
     --halftone `
     --output-base "projects/sample-book/assets/illust/vol01/vol01_ch01"
   ```
   将同步产出 `vol01_ch01_color.jpg`（供连载平台）与 `vol01_ch01_mono.jpg`（供文库本 EPUB）。

   透明立绘用 `python scripts/mono_halftone.py clean-rgba --input raw.png --output clean.png`。封面、书脊和腰封用 `python scripts/mono_halftone.py cover --input art.png --title 书名 --author 作者 --obi 腰封 --font 字体.ttf --out-dir jacket`。

### Step C｜云端 `ai-toolkit` LoRA 训练集一键打包（可选进阶）

```powershell
python scripts/dna_compiler.py export-lora-pack `
  --dna "projects/sample-book/bible/visual_dna.json" `
  --character hayakawa_sumino `
  --images-dir "projects/sample-book/assets/illust/refs/heroine" `
  --out-dir "projects/sample-book/assets/illust/lora_packs/hayakawa_sumino"
```
自动生成带触发词 `.txt` 标词、兼容 `dsh-plugin-comfy-scratch` 的 `ostris/ai-toolkit` YAML，以及强制人工确认的 `approval_precheck.json`。

### Step D｜增量织入 `publish_volXX.json` 并一键重编精装 EPUB

```powershell
python scripts/epub_weaver.py weave `
  --manifest "projects/sample-book/publish_vol01.json" `
  --plan "projects/sample-book/assets/illust/vol01/weave_plan.json" `
  --run-publisher `
  --illust-mode mono
```
`epub_weaver.py` 先核验每条 `insert.after_match` 是否在目标 `unit_index` 原文中精确命中、检查所有图片存在性，随后增量写回 `publish_volXX.json` 并调用 `volume_publisher.py release & verify` 跑通零 Markdown 残留与 EPUB 3.0 XML 门禁。

---

## 视觉质检子代理规程（缓存隔离红线）

严禁在主对话直接 `read_file` 打开成图 PNG/JPG。每批成图完成后，调用只读 `research` 子智能体（默认指定 `Model="pro"`，快速验边可用 `Model="flash"`）检查以下四项并仅返回纯文本 JSON/要点：
1. **五官与解剖**：瞳色/发色是否符合 `visual_dna.json` 色板、手指数量是否正常、服装道具是否串戏；
2. **零脏字污染**：画面中是否出现乱码假汉字、伪英文水印或签名；
3. **封面排字避让**：若为 `cover`，核验顶部 `y=0..140` 书系标与底部 `y=1120..1600` 书名区是否遮挡人物面部、手部核心相机或关键道具；
4. **黑白网点层次**：若为 `bunko_mono`，核验白底是否纯净无灰底框、线稿是否清晰不糊黑。

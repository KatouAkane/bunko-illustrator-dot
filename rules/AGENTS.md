# Bunko Illustrator — 潮路文库原画与双模插画铁律

当本插件处于启用状态并处理轻小说角色原画设定、封面底图、卷首彩插口绘、章中黑白网点/全彩插画或 EPUB 插图织入请求时，必须严格遵守以下六条铁律：

1. **原画先行与三阶锁脸（Visual DNA First）**：
   - 未冻结目标书目的 `projects/<book>/bible/visual_dna.json`（含不可变身份 Tag、配色 HEX、服装槽位与器物锚点）之前，严禁直接跑正文插画或封面。
   - **Step A** 先渲染角色标准三视图 + 4 表情原画设定卡与核心器物设定图，经人工确认后回填 `locked_ref_image`；
   - **Step B** 渲染封面、口绘与章中插画时自动挂载 `locked_ref_image`（权重 `0.65–0.80`）+ 锁死身份 Tag；
   - **Step C** 支持一键打包已确认原画为 `comfy-scratch` 云端 `ai-toolkit` 规范 LoRA 训练集（含 `.txt` 标词与强制人工审批预检单）。

2. **RX 9070 XT 16G 三条硬件防死锁红线（静态 100% 拦截）**：
   - **`VAEDecodeTiled` 锁死 `tile_size = 512, overlap = 64`**（严禁裸 `VAEDecode` 或 `< 512`，防 HIP 静默死锁）；
   - **默认单遍 `KSampler` + 纯像素放大（`ImageScaleBy` / `ImageUpscaleWithModel`）**（严禁隐式串联第二 `KSampler` 或 `LatentUpscale`）；
   - **`Krea 2 Turbo` 锁死 `cfg = 1.0`**（大遮罩重绘无条件阻断 `cfg > 1.0`）；
   - **串行与显存解放**：严格 `batch_size = 1, concurrency = 1`；每批出图完毕自动 `POST /free` 卸载显存；10 分钟心跳超时判定死锁后立即拉黑该 Seed，严禁同 Seed 重排。

3. **纯 Comfy 工作流与角色卡双向互通**：
   - 本机 `:8188` 在线时，v1 角色走 Illustrious，v2 角色走 NoobAI V-Pred + ZSNR，器物可选 Krea 2 Turbo。同步导出 `review_first` 的 `.csrecipe.json`。V-Pred 禁止 DifferentialDiffusion、ConditioningCombine 及低于 0.20 的裸罩染。
   - 未连接 Comfy 时只导出原生图和可审阅的 L4 任务包，不切换引擎，也不宣称已出图。禁止用人体人偶或颈部剪贴替代绘制。
   - `--style-lib` 仅在本机只读使用，禁止将外部素材或其派生工作流提交仓库或上传云端。公开交换角色卡时使用 `export-card --public-only`。

4. **「日轻黑白网点 + 全彩 CG」双模与文字物理分离**：
   - 支持 `bunko_mono`（默认文库内页：高反差曲线 + 纸纹白底净化 + 45° 细腻漫画网点）、`full_color`（封面/口绘/平台彩插）与 `dual`（同构图一鱼两吃同步产出 `*_mono.jpg` 与 `*_color.jpg`）。
   - **严禁**在生图提示词中要求模型绘制任何汉字书名、作者名、腰封或台账数字；所有封面排印与设定卡批注一律由本地 Python `Pillow` 调用 `NotoSerifSC-VF.ttf` / `NotoSansSC-Medium.otf` 矢量绘制。

5. **主会话图像缓存隔离（TTFT Hygiene）**：
   - 超长写作或编码主会话**严禁**直接 `read_file(*.png/*.jpg)` 审图；
   - 五官/手指崩坏检查、文字禁区检查与封面排字防遮挡坐标核验，一律派发只读 `research` 子智能体（默认指定 `Model="pro"` 以映射 Neon/高能力推理层避免继承宿主 `Carbon` 3× 计费，常规快速验边可用 `Model="flash"`）返回纯文本坐标与质检结论。

6. **单源真值织入 `volume_publisher.py`**：
   - 所有定稿插画统一落盘至小说工作区 `projects/<book>/assets/illust/volXX/`，由 `epub_weaver.py` 增量回写 `publish_volXX.json`（`cover.art_path`、`illustrations.frontispiece`、`illustrations.character_sheets`、`illustrations.inserts`），并联动 `volume_publisher.py release` 与 `verify` 跑通零残留验收。

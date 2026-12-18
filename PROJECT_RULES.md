# PROJECT_RULES — `bunko-illustrator` 项目宪法（v0.3 · Wave Plus W2 契约冻结）

> **定位**：面向 Antigravity 的**日本轻小说原画设定、赛璐璐分层立绘/拆卡、黑白网点/全彩双模插画与文库装帧插件**（仓库源码遵循根目录 `PolyForm Noncommercial License 1.0.0`，第三方依赖与创作者产出豁免见 `THIRD_PARTY_NOTICES.md`），底层与姊妹项目 `../dsh-plugin-comfy-scratch`（Comfy 积木工坊）协议互通，上层与外部轻小说出版工作区的 `volume_publisher.py` 无缝咬合。

---

## 1. 宿主形态与插件合规红线（Antigravity Plugin Spec）

1. **标准包结构**：源码维护于本仓库根目录，通过 `sync-plugin.ps1` 一键镜像同步至 `~/.gemini/config/plugins/bunko-illustrator/`：
   ```text
   bunko-illustrator/
   ├── plugin.json                        # 仅含官方白名单顶层字段 (name/displayName/version/description/logo/suggestedPrompts)
   ├── assets/logo.svg                    # >=128x128 10%留白高对比方形图标
   ├── rules/AGENTS.md                    # 纯 Markdown 无 frontmatter 常驻装帧铁律
   ├── skills/bunko-illustrate/
   │   ├── SKILL.md
   │   └── scripts/                       # 0-Token Python 引擎 (dna_compiler.py, comfy_runner.py, mono_halftone.py, epub_weaver.py)
   ├── schemas/visual_dna.example_book01.json
   └── tests/                             # 单测 + RX 9070 XT 离线仿真回归测试
   ```
2. **生命周期禁令**：严禁通过脚本直接写 `~/.gemini/config/config.json` 或调用受限 RPC；交付后统一提供 `[bunko-illustrator](customization://bunko-illustrator)` 供用户在 Customizations 页面管理。

---

## 2. 跨项目复用与 RX 9070 XT 16G 硬件防死锁红线（与 `comfy-scratch` 对齐）

1. **直接复用姊妹项目资产（严禁重造不一致词表）**：
   - 双语标签词典：同步转换自 `../dsh-plugin-comfy-scratch/src/shared/danbooru-zh-dict.ts`（644 词条）与 `model-packs.ts`；
   - 导出兼容：每次提交 ComfyUI 渲染的同时，在小说工程 `assets/illust/workflows/` 下落盘一份可拖入 **DSH `Comfy 积木工坊`** 直接识别并进入「局部手绘重绘（Inpaint）」的安全配方 `.json`。
2. **纯 Comfy 在线/离线双态路由（与 `rules/AGENTS.md` 铁律 3 对齐）**：
   - **本机 `:8188` 在线**：v1 角色走 **`Illustrious (SDXL)`** Danbooru 标签流，v2 角色走 **`NoobAI V-Pred + ZSNR`**，纯环境/复古器物特写可选 **`Krea 2 Turbo`** 自然语言流，同步导出 `review_first` `.csrecipe.json`。
   - **未连接 ComfyUI（`:8188` 离线）**：仅导出原生图、可审阅的 `.csrecipe.json` 与 L4 离线任务包，**严禁切换外部生图引擎（不降级至 `image-generator` / `Banana 3`），也不宣称已出图，严禁用 3D 人偶或颈部剪贴替代绘制**。
3. **RX 9070 XT 16G 三条实测崩溃红线（工作流编译器强制静态拦截）**：
   - **`VAEDecodeTiled` 锁死 `tile_size = 512, overlap = 64`**（严禁 `< 512`，防 HIP 静默死锁）；
   - **默认单遍 `KSampler` + 纯像素/线条放大**（严禁隐式串联第二 `KSampler`）；
   - **`Krea 2 Turbo` 锁死 `cfg = 1.0`**；
   - **串行与显存解放**：严格 `batch_size = 1, concurrency = 1`；批量出图完毕自动调用 `POST /free` 卸载模型释放显存；10 分钟心跳超时判定死锁后严禁同 Seed 重排。

---

## 3. “原画先行”与跨图锁脸一致性协议（Visual DNA First）

1. **未立原画禁跑正文插图**：对任何新书（如 `sample-book`），必须先从 `bible/{world_and_hooks.md, voiceprints.md}` 编译并冻结 `projects/<book>/bible/visual_dna.json`：
   - 锁定每位角色的**不可变身份 Tag（发型/发色/瞳色/身高体型）**、**配色 HEX**、**服装槽位差分（`summer_uniform` / `casual_rain` / `hoodie_disguise`）**与**绑定器物锚点**。
2. **三阶锁脸流水线**：
   - **Step A（原画设定卡）**：优先渲染每位主角的「标准角色三视图 + 4 表情设定原画卡（Character Sheet）」及核心器物设定图，经人工确认后标记 `locked_ref_image`；
   - **Step B（参考垫图锁脸）**：渲染封面、口绘彩插与章中剧情插画时，ComfyUI 工作流自动挂载对应角色的 `locked_ref_image`（IP-Adapter / Reference-only 权重 `0.65–0.80`）+ 锁死核心身份 Tag；
   - **Step C（LoRA 训练集一键导出）**：支持将已确认的多角度原画一键导出为 `comfy-scratch` 云端 `ai-toolkit` 规范的角色 LoRA 训练包（含自动打标 `.txt` 与审批预检单）。

---

## 4. 「日轻黑白网点 + 全彩剧情 CG」双模渲染与缓存隔离铁律

1. **三档色彩模式（`--style-mode`）**：
   - `bunko_mono`（默认文库内页）：`Illustrious` 轻小说黑白钢笔线稿/水墨灰阶提示词 + Python 确定性高反差曲线、纸纹白底净化与可选细腻网点（Halftone Screentone）后处理，适配 EPUB 电子书与墨水屏；
   - `full_color`（封面 / 卷首口绘 / 国内平台手机端吸睛章内 CG）：清透日轻赛璐璐半厚涂全彩渲染；
   - `dual`（同构图一鱼两吃）：同一张分镜构图同步产出 `*_color.jpg`（供刺猬猫/SF/菠萝包上传）与 `*_mono.jpg`（供文库本 EPUB 织入）。
2. **文字与画面物理分离**：
   - **严禁**在生图 Prompt 中要求模型直接绘制汉字书名、作者名或台账数字；
   - 所有封面文字、腰封与角色设定卡批注一律由本地 Python `Pillow` 调用 `NotoSerifSC-VF.ttf` / `NotoSansSC-Medium.otf` 矢量排印。
3. **主会话图像缓存隔离（TTFT Hygiene）**：
   - 超长写作/编码主会话**严禁**直接 `read_file(*.png/*.jpg)`；
   - 成图拼写、五官崩坏、手指数量及封面文字遮挡检查（面部、手部关键器物等）一律派发只读 `research` 子智能体（显式指定 `Model="pro"` 或快速验边 `Model="flash"`，避免继承宿主 `Carbon` 3× 计费）返回纯文本像素坐标与质检结论。

---

## 5. 与外部轻小说工作区 `volume_publisher.py` 的单源对接契约

插件产出的所有定稿资产统一落盘至 `<NOVEL_WORKSPACE>/projects/<book>/assets/illust/volXX/`，并自动增量回写 `projects/<book>/publish_volXX.json` 的以下标准槽位，实现一键重编入书：
- `cover.art_path`: 无字 3:4 封面底图路径；
- `illustrations.frontispiece[]`: 卷首彩插口绘数组；
- `illustrations.character_sheets[]`: 卷首角色设定原画页数组；
- `illustrations.inserts[]`: 按 `unit_index` + `after_match`（「3 秒微距慢放」原文锚点句）精确定位的 `{ src_mono, src_color, caption }` 织入清单。

---

## 6. 单一硬门禁（Single-Command Gate）

每轮里程碑交付前必须真实跑通（自动在系统临时目录执行测试并强制核验零 `__pycache__`）：
- **Windows 本机**：`powershell -NoProfile -ExecutionPolicy Bypass -File .\check.ps1`
- **Linux 云端沙盒（`Dot` / CI）**：`python3 -B scripts/check_portable.py`
（覆盖：RX 9070 XT 三条红线静态拦截测试、`visual_dna.json` Schema 校验、645 词条双语 Tag 编译测试、非原生生图引擎阻断与 `clean-rgba` 后处理测试、离线 ComfyUI `:8188` Mock 渲染测试、黑白灰阶网点后处理无损测试，以及回写 `publish_vol01.json` 端到端回归测试）。

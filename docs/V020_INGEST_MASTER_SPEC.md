# `bunko-illustrator v0.2.0` 小说工作区插画引擎并入与 `bunko_core` 重铸施工宪章

> **状态**：2026-12-16 经 4 轮 `/grill-me` 拍板冻结（承接 [SE_MASTER_ROADMAP.md](../../../docs/SE_MASTER_ROADMAP.md) Stage 1 & [ILLUSTRATION_HISTORY_AND_IRON_LAWS.md](ILLUSTRATION_HISTORY_AND_IRON_LAWS.md) 十四章血泪铁律）。
> **发行定位**：**文库双模插画与动画原画垂类引擎（`PolyForm Noncommercial License 1.0.0` · 主仓 Private / 脱敏影子仓 Public）**。

---

## 1. `/grill-me` 四问锁定的不可违背边界契约

1. **选项 1B 折中护城河（公开底座节点兼容 vs 私享黑科技独占）**：
   - **下沉至公开版 `dsh-plugin-comfy-scratch`（仅基础节点与安全防呆兼容）**：支持 `NoobAI-XL V-Pred (ModelSamplingDiscrete: v_prediction + zsnr=true)`、`noobIPAMARK1 + CLIP-ViT-bigG-14` 原生动漫锁脸节点、双路 `CLIPTextEncode + ConditioningConcat` 物理断仓，以及静态拦截 `V-Pred (ZSNR) + DifferentialDiffusion` 步进冻结假去噪陷阱——确保 `bunko-illustrator` 产出的 `.csrecipe.json` 拖入积木工坊图形界面 100% 不断链。
   - **100% 锁死于私享 `bunko-illustrator` 独占（严禁下沉公开版）**：
     - 茜色文库 `S1~S3 / H1~H4 / SH1~SH5 / DB_70_30` 画师权重黄金配比库（`skills/bunko-illustrate/data/illust_styles/jp_bunko_style_library.json`）与三层画室规范 `art_profiles/*.json`（通用去 AI 底座、茜色透明水彩、电击跨题材独立画师模板）；
     - **CSP 真人画师去 AI 后处理引擎（`bunko_core/csp_finisher.py`）**：去 31% 数码软喷枪一影硬边分块、`1.5~2.0px` 水彩境界（`Suisai Kyokai`）、顶层正片叠底重勾线 + `#7A463E` `色トレス`（受光破线 & 闭塞压实）、`-52°` 手腕微颤彩铅排线，以及平涂率/白纸零假噪点（`std == 0.0`）法医探针（必须实现 `Pillow + NumPy/SciPy` 无 `cv2` 强依赖跨平台运行，有 `cv2` 时可选加速）；
     - **五型手部生物力学矩阵 `hand_biometrics_matrix` + `1024×1024` 局部纯 `NoobAI` 双导轨精修器（`bunko_core/hand_dual_rail.py`）**：右手单食指侧视平搭快门 + 下三指握黑蒙皮前握把，左手掌心微朝上 `1 + 2 + 1` 肌腱并拢托底扶镜 + `1.00 : 0.65 : 0.45` 三节递减骨长比；生成 `21 点少女 OpenPose (end=0.56)` + **解析三维渐缩胶囊圆台 `Depth` 指尖锥度场（`r_MCP=11px → r_PIP=9.5px → r_DIP=8.0px → r_TIP=5.8px` + 1970s 尖顶五棱镜黑单反体块，`end=0.60`）** 双控制图，后 40% 步松绑交纯 `NoobAI + noobIPAMARK1` 勾彩铅窄指甲，强制内置 `assert mean_masked_diff > 10.0` 真去噪硬断言与 4-Seed 择优；
     - **LT 三阶物理分色文库黑白引擎**（严禁彩图直接去色转灰；输出深墨主线 + `tsuyabeta` 纯黑发丝高光实地 + `#FFFFFF` 肤/白衫净化 + `45°` 定向无摩尔纹圆点网）与 **3:4 封面/书脊/日系腰封（Obi）矢量排印**。

2. **贯彻【红线 #1】彻底废除并静态封杀 `Nano Banana 3 / image-generator`**：
   - 在 `bunko_core`、`comfy_runner.py`、`dna_compiler.py`、`SKILL.md` 与 `rules/AGENTS.md` 中**彻底移除 `--engine nano_banana_3` 与 `agy_image_generator_fallback` 路由**，并在编译器新增静态红线硬阻断 `nano_banana_3` / `.vrm` 3D 人偶碰人体 / 颈部抠头拼贴 / `V-Pred < 0.20` 极低噪裸 Glaze；
   - 保留纯本地通用像素压缩工具 `mono_halftone.py clean-rgba`（供 Comfy `BiRefNet / LayerDiffuse` 透明立绘零损除隐藏彩噪减重 60%+）；
   - 当本机 `ComfyUI (:8188)` 未启动且未传入远端隧道 URL 时，自动无痛产出 **「100% 纯开源 ComfyUI `.csrecipe.json` 安全配方 + Colab `L4`（15 分钟保活 + 2 秒本地回传）一键执行任务包」**。

3. **全年龄画风入仓 + 本地外部私有专库（`--style-lib`）100% 物理隔离**：
   - 全年龄 `jp_bunko_style_library.json` 与 3 套 `art_profiles` 已随本仓内置于 `skills/bunko-illustrate/data/`；
   - `bunko_core/style_vault.py` 暴露通用 `--style-lib <local_json_path>` 外部画风库挂载参数，使用户本地私有样式目录永远留在本地磁盘按需只读加载，**严禁拷入任何 Git 仓库或上传 GitHub / Cloud `Dot`**。

4. **两步无痛切换（先 Stage 1 `Dot` 重铸正规军，验收后再退役小说仓散落脚本）**：
   - 已归仓待重铸原型位于 `skills/bunko-illustrate/scripts/staged_novel_engines/{csp_finisher.py, prompt_compiler.py, colab_l4_bootstrap_s3_h4.py}`；
   - Stage 1 由云端 `Dot` 重铸收敛进 `skills/bunko-illustrate/scripts/bunko_core/`（单文件 `<= 800` 行，保留原顶层 CLI 兼容壳并清理 `staged_novel_engines/` 临时目录），跑绿 `python3 -B scripts/check_portable.py`；
   - 本机双轨验收 `PASS` 并执行 `sync-plugin.ps1` 热同步后，再将外部写作工作区内散落旧原型脚本归档收口，直接调用正式版 `bunko-illustrator v0.2.0` 连接 Colab `L4` 执行双路线实测验收。

---

## 2. `bunko_core/` 目标模块拆分拓扑（单文件硬上限 `<= 800` 行）

```text
skills/bunko-illustrate/scripts/
├── bunko_core/
│   ├── __init__.py
│   ├── schema.py              # Visual DNA v1/v2 (含 hand_biometrics_matrix) & .character-card.json 双向校验与回写
│   ├── style_vault.py         # 内置 S1~H4/SH 画风库 + 3 套 art_profiles + 外部本地 --style-lib 安全加载器
│   ├── prompt_compiler.py     # 去伪存真双路 ConditioningConcat、嵌套括号转义、污染词/Banana3/.vrm 静态红线拦截
│   ├── recipe_compiler.py     # RX 9070 XT / NoobAI V-Pred ZSNR (禁 DifferentialDiffusion) / noobIPAMARK1 / 2~3人分区 .csrecipe.json 导出
│   ├── hand_dual_rail.py      # 1024x1024 21点少女 OpenPose (1:0.65:0.45 + 1+2+1) + 解析 3D 渐缩圆台 Depth 锥度场生成器 & mean_masked_diff 硬断言
│   ├── csp_finisher.py        # Pillow+NumPy/SciPy 跨平台去软喷枪一影分块、1.5px 水彩境界、#7A463E 色トレス、-52° 彩铅排线与去 AI 法医探针
│   ├── halftone_lt.py         # LT 三阶物理分色文库黑白、45° 网点与 clean-rgba 透明 PNG 除彩噪
│   ├── cover_typography.py    # 3:4 文库封面、书脊、日系腰封（Obi）与原画设定卡矢量排印
│   ├── colab_l4_bootstrap.py  # Colab L4 纯开源武器库一键部署（含 AttentionCouplePPM 补丁）、15min 保活与 2s 回传任务包编译
│   ├── runner.py              # :8188 / 隧道直连串行队列、10min Watchdog、:8188<->:8019 8G 显存礼让与离线纯 Comfy 任务包产出
│   └── epub_weaver.py         # publish_volXX.json 增量织入与 volume_publisher.py 联动核验
├── dna_compiler.py            # 薄 CLI 兼容入口 (<= 250 行)
├── comfy_runner.py            # 薄 CLI 兼容入口 (<= 250 行)
├── mono_halftone.py           # 薄 CLI 兼容入口 (<= 250 行)
├── epub_weaver.py             # 薄 CLI 兼容入口 (<= 200 行)
└── sync_comfy_scratch_assets.py
```

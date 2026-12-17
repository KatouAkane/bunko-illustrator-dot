# PROGRESS — `bunko-illustrator`（潮路文库原画与双模插画插件）

## 当前状态
- **当前版本**：**`v0.2.0`（`G1→G9` 云端重铸 + Windows 11 终审脱敏基线 + `PolyForm-Noncommercial-1.0.0`）**。
- **仓库拓扑**：正式主仓 `origin` 保持 `PRIVATE`；脱敏无历史孤儿快照同步至公开影子仓 `bunko-illustrator-dot`（`PUBLIC`），供 `Wave Plus W1 (G14→G18)` 推进 TV 动画赛璐璐分层立绘与 `K1/K2` 双原画关键帧引擎。
- **已交付核心**：模块化 `bunko_core/*`（单文件 `<=786` 行）、静态封杀非原生生图/3D 人偶碰人体、落地 `V-Pred/ZSNR`、`1024×1024` 3D 胶囊截锥手部双导轨、`csp_finisher` 水彩铅笔去 AI 噪点、LT 三阶网点、`:8188 ↔ :8019` 8GB 显存空闲礼让、Windows 原子导出防锁与跨仓逐字节对齐 3352B Iris `.csrecipe.json`（SHA-256 `8d033e4c...`）。
- **验证与诚实边界**：Windows 11 `.\check.ps1` 与 `check_portable.py` 51 项测试全绿（`0` `__pycache__`）；真实 Colab L4 GPU 出图与实书织入留待独立实测会话执行。

## 里程碑路线图
- [x] **`T000`｜顶层契约、RX 9070 XT 安全红线继承与 Visual DNA 合成样板冻结**
- [x] **`M1`｜Antigravity 插件标准包 + `dna_compiler.py` + `comfy-scratch` 645 词库同步与积木配方导出器**
- [x] **`M2`｜`bunko_core/*` `v0.2.0` 模块化重铸（`V-Pred/ZSNR`、`1024` 手部双导轨、`csp_finisher`、LT 网点、3352B Iris 跨仓对齐）**
- [ ] **`G14 (Wave Plus W1)`｜`anime_cel_profiler.py` 官方无损静帧赛璐璐色板提取（`ΔE2000 <= 3.5`）+ `tv_anime_cel` `3×3` 眨眼/口型 RGBA 分层立绘包 + `K1/K2` 双原画关键帧工作流**
- [ ] **`M3`｜目标书目第一卷角色三视图原画卡 + 卷首彩插口绘 + 章中双模插画实测织入 `publish_vol01.json` 导出精装 EPUB**

## 新会话 5 秒接力启动口令
> 在 Antigravity 打开工作区，输入：
> `读取 projects/bunko-illustrator/PROJECT_RULES.md 与 PROGRESS.md，检查最新门禁状态并推进当前待办里程碑。`

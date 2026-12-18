# PROGRESS — `bunko-illustrator`（潮路文库原画与双模插画插件）

## 当前状态
- **当前版本**：**`v0.3.0-w2`（`Wave Plus W1+W2 · G14/G18/G19/G23` + Windows 11 双轨终审封版 · `PolyForm-Noncommercial-1.0.0`）**（2026-12-18）。
- **仓库拓扑**：正式主仓 `origin` 永久 `PRIVATE`；公开影子仓 `bunko-illustrator-dot` 仅同步无历史单提交脱敏孤儿快照。
- **Wave Plus W1+W2 新增能力**：
  - **`G14`**：真 CIEDE2000（$\Delta E_{2000} \le 3.5$）赛璐璐色板提取与二分硬边量化（`cel_style.py` / `cel_style_cli.py`）、`3×3` 眼口差分分层立绘包校验与安全发布（`puppet_pack.py` / `puppet_pack_cli.py`）、绑定外部 3D 硬表面 `depth`+`lineart` 的 `K1/K2` 双原画 `.csrecipe.json` 导出（`dual_keyframe.py` / `dual_keyframe_cli.py`）；
  - **`G19`**：轻小说/歌词自动整集拆卡编译器（`novel_to_cuts.py`，三档 60/25/15 配额 + Flow Universe v1 信封）与多角色同框身高比例锁（`settei_scale_lock.py`）；
  - **Windows 11 终审修复**：修复 `puppet_pack_cli.py` 与 `novel_to_cuts.py` 在 Windows 11 Python 3.12 NTFS 下 `lstat`/`fstat` `st_ctime_ns` 漂移（改为 `st_birthtime_ns` + `st_mtime_ns` + `st_size` + `samestat` 钉死），并消除 `PROJECT_RULES.md` 与 `rules/AGENTS.md` 离线引擎路由冲突。
- **验证与诚实边界**：Windows 11 `.\check.ps1` 与 `check_portable.py` 71 项单测全绿（`0` 失败、`0` `__pycache__`），3352B Iris `.csrecipe.json`（SHA-256 `8d033e4c...`）零漂移；真实 Colab L4 GPU 出图与实书织入留待独立实测会话执行。

## 里程碑路线图
- [x] **`T000`–`M2`（`v0.2.0`）**｜插件标准包、`bunko_core/*` 模块化、`V-Pred/ZSNR`、`1024` 手部双导轨、`csp_finisher`、LT 网点与 3352B Iris 跨仓对齐
- [x] **`Wave Plus W1+W2`（`G14/G18/G19/G23` · `v0.3.0-w2`）**｜赛璐璐色指定量化、`3×3` 分层角色包、`K1/K2` 双原画配方、整集自动拆卡与多角色身高锁（71 测试 + Windows 11 终审 PASS）
- [ ] **`M3`**｜目标书目第一卷角色三视图原画卡 + 卷首彩插口绘 + 章中双模插画实测织入 `publish_vol01.json` 导出精装 EPUB

## 新会话 5 秒接力启动口令
> 在 Antigravity 打开工作区，输入：
> `读取 projects/bunko-illustrator/PROJECT_RULES.md 与 PROGRESS.md，检查最新门禁状态并推进当前待办里程碑。`

# Bunko Illustrator · G1 / Stage 1 协议与离线重构

**状态：Linux 便携门禁通过，保留 Draft，不代表发版或真实成图验收。**

- 仓库：`KatouAkane/bunko-illustrator-dot`；[Draft PR #1](https://github.com/KatouAkane/bunko-illustrator-dot/pull/1)，`dot/g1-stage1-protocols` → `main`。
- 代码锚点：[6cd14cf](https://github.com/KatouAkane/bunko-illustrator-dot/commit/6cd14cf2749f0226703d3722373678116c4be0be)。[Push #46](https://github.com/KatouAkane/bunko-illustrator-dot/actions/runs/49617708454) 和 [PR #47](https://github.com/KatouAkane/bunko-illustrator-dot/actions/runs/49617723368) 均成功。
- 执行环境：GitHub Actions Ubuntu / Python 3.12。运行 `python3 -B scripts/check_portable.py`；[门禁日志](https://github.com/KatouAkane/bunko-illustrator-dot/actions/runs/49617723368/job/152804280930) 显示 `Ran 49 tests`、`OK (skipped=2)`，即 **47 通过、2 跳过、0 失败**。验证了 29 个 Python AST、2 个 PowerShell AST、`git diff --check` 及无字节码残留检查。未在 Windows 上运行 `check.ps1`。

## 改动与复核路径

| 范围 | 已验证内容 |
| --- | --- |
| 兼容入口 | 四个顶层脚本保留原 CLI，转至 `skills/bunko-illustrate/scripts/bunko_core/`。旧临时目录三个脚本均已迁移后移除。最长核心模块 786 行；入口上限及目录清理均由测试检查。 |
| 角色协议 | [角色卡测试](tests/test_bunko_cards.py) 用同一份 UTF-8 无尾换行 Iris 输入，真实运行 v1/v2 `ingest-card` 与 `export-card --public-only`。另测 Unicode ID、含逗号的单条标签、冲突与非法引用拒绝。 |
| 原生 Comfy | V-Pred / ZSNR、双路 ConditioningConcat、参考图锁、两至三人遮罩、512/64 分块解码、Krea2 CFG、单采样与低噪拦截。便携 `.csrecipe.json` 保留第二路位置文字与断开的分区说明，实际空间遮罩在原生图中通过 AttentionCouplePPM 执行；不把文字定位当成真实遮罩。 |
| 调度 | 模拟串行渲染、10 分钟看门狗、种子黑名单、自动释放、低于 8 GiB 时的 Muse 礼让。仅已声明 `free_if_idle` 的回环工作进程允许请求空闲释放；遇 409 停止提交。 |
| 离线包 | 验证 ZIP 清单、原生图、配方、只读预览和受限的 PPM Schema 兼容转换。L4 入口每 2 秒轮询结果，15 分钟心跳仅用于进行中的任务；不承诺实际回传延迟。需要预装已审核的依赖、节点及模型。 |
| 画面与装帧 | 合成像素验证 1024 双导轨、21 点骨长、锥度、四个独立模拟种子及 `mean_masked_diff > 10`；验证水彩与铅笔处理、纸白实测 `white_noise_std == 0.0` 及反例、LT 网点、透明通道清理、3:4 封面/书脊/腰封、单卷清单与锚点。 |
| 素材 | 本地只读 `--style-lib` 禁止远程和云任务打包。动态同步器使用受限 TypeScript 字面量解析，可解析共享模型的 `.filename`，缺失引用或不完整源拒绝写入。仓内使用合成输入验证，不携带外部素材。 |

## 跨仓配方证据

[Bunko 真实导出测试](tests/test_bunko_integrations.py#L38-L59) 只固定两个时间戳，采用紧凑 UTF-8 序列化。Iris 配方 **3352 字节**；SHA-256：

`8d033e4c43379d8444f3da61bddd37457345cd7b8d071bb2c46e25b7ca98938f`

参考锁块沿 `model_1 → reference_1 → prompt_pos_1` 激活；采样器输入保留 `model_1` 的 MODEL_PIPE，不直接连接锁块的 LORA_CHAIN。声明 `comfyui_ipadapter_plus` 依赖。

配套 Comfy Studio 在 `f122568` 的 [Push #43](https://github.com/KatouAkane/comfy-scratch-studio-dot/actions/runs/49617755679) 与 [PR #44](https://github.com/KatouAkane/comfy-scratch-studio-dot/actions/runs/49617770237/job/152804540796) 均通过。其 `tests/g1-stage1-protocols.test.ts` 共 8 项通过，使用同一字节样本验证 `importCsrecipeJson → compileWorkspaceAst`，并验证旧端口连接触发 `E_SLOT_TYPE_MISMATCH`。这是两仓独立门禁对同一固定样本的验证。

## 修复与未覆盖项

- 首次运行的 pip 缓存缺少可散列的依赖清单；添加与门禁依赖一致的 `requirements.txt`，未修改工作流、检查条件、权限或仓库设置。
- [中间红测 #43](https://github.com/KatouAkane/bunko-illustrator-dot/actions/runs/49617559148/job/152803602959#step:5:115) 证实旧配方为 3332 字节且摘要不符。修复连接和依赖后，#46 与 #47 已通过相同断言。被后续提交取代而取消的运行不计入成功。
- `test_dsh_comfy_scratch_real_ts_compiler_accepts_exported_recipes`：CI 缺少相邻仓库构建产物或 Node。两端的同一固定样本证据不等于两个完整工作区的联合运行。
- `test_weave_and_verify_real_book01_copy_with_volume_publisher`：CI 缺少外部小说工程或 `volume_publisher.py`。自包含的清单织入与锚点测试通过。
- 未运行 GPU/Colab 真机、实图质检、出版或发布操作。GitHub 显示现有 checkout/setup-python 运行时迁移警告，不影响上述门禁结果。

本地复核入口与示例见 [README](README.md)。本分支不执行合并、安装、宿主同步或自动外发。


## G18 Wave 1 保底验收（2026-12-18 JST）

- 四仓交叉基线：Bunko `bdc5a527c10b002481cb62bd1ece395cd1df8b03`；Comfy `74fc28fc4fbecffdc59ae1693fc2c840952da817`；MuseWish `772bd799a40767123e2d05437df57ad4af869536`；Flow `56ed31619a5cda1fbd1b979ba00e6883d42af393`。本节是报告补记，不替代这些已跑产物的原始收据。
- [G18 联跑](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50115394130) 17 步退出 0，收录 38 项输入；加固复跑的 MP4、原 WAV/PCM16、ASS/VTT 均逐字节一致。[回放包](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50115394130/artifacts/17145581772) 为合成数据，保留至 2026-12-25 02:38 JST，不是永久归档。
- 画面审计：1280×720、24 fps、288 帧、12 秒；PTS 首尾 0 / 287000（1/24000）。Iris 运动/口型取样第一句约 0.33–0.92 秒，第二句约 4.50–5.79 秒；另一路 Twin 不应驱动 Iris（核对线索，非主观观测）。黑板连续可读性、光包边缘观感仍待原生验看。
- 波形审计：独立 WAV 24 kHz 双声道 PCM16，288000 采样帧；闪避 -7.5000 dB，原 WAV -14.0 LUFS / -4.1 dBTP；MP4 AAC 的 1197 个 40 ms 窗（10 ms 步进）最低相关 0.99808、最差绝对增益差 0.172 dB。计量不替代试听。
- **原生双遍视听未执行**：云端控制界面未提供可供助手直接接收的连续有声回放。本保底封存按指令采用画面/波形量化替代，不宣称已看完或听完，也不把它算作真机验收。
- 同线程 Top-10 / Fix-Top-3：① 子进程超时与清理（已修）；② 局部掉音、增益/尾长异常（已修）；③ 输入篡改/发布前分支漂移（已修）；④ 主观原生 AV；⑤ 源 WAV 与交付 AAC 响度不可混称；⑥ 工具链版本重现；⑦ Windows 11 真机；⑧ 实际 GPU/桌面绘图软件；⑨ preflight 结构化故障报告；⑩ 单镜头及占位字幕的覆盖限制。前三项修复以已链接复跑为证，未修改 Wire A–D。

本仓口径：Bunko：合成 Iris 3352 B，色差 ΔE 0.0，G14 身高及 K1/K2 生效证据；未实测外部生成模型。

## G23 Wave 2 机器验收记录

- 六卡专用联跑：[50201733065](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50201733065)，四站实际退出码均为 0。Flow 同源普通 [Dot Gate 50201733072](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50201733072) 另行全绿。验收绑定下列实现 SHA；本档案提交不改实现。
- 准确来源：Bunko `1f31d4a787d14777edcafa06a78c2afe137fdb52`；Comfy `027c69ece2590c4dc79e4f1e94f9f4f6bc5bbd7d`；MuseWish `d0291c999dd268875e7a35e47ce9bb4225bfdeb2`；Flow `5b59c4a53410d501ae7e888998316340cf231274`。Flow 的 G22 先行基线 `2f94dd18504d51c37ee155b3e20a6f553d38b5a0`。
- [合成回放与五轨工程](https://github.com/KatouAkane/flow-video-director-dot/actions/runs/50201733065/artifacts/17184538458)：12 秒、24 fps、288 帧；回放 MP4 SHA-256 `0653eb7601a596cd94921da1e97308e0e4c2a42952165d834380b2b47defc8bc`，五轨包 `132f0e30356db0f471aa3c0ff674785fda4697da3a03bc273e9d4d302e52115c`。外层 GitHub artifact 由 Actions 保留至 2026-12-25 10:32 JST，不是永久文件库。
- 同线程 Fix-Top-3：① 从真实四仓入口、校验实时分支与完整有界收据；修复首轮 Flow 将 Job 的切段 ID 读错，复跑四站 exit 0。② 验实际 B/姿势/像素，单层改动、13 PNG 未改、Twin 清单相同，前两卡各 28 帧检验说话者与闭口听者。③ 验三个实际渲染平面与同钟的两条 Muse 前母带 PCM，不复用扁平轨；独立解码查 Alpha/起点/长度，另以原主混输出预演。
- Top-10 余项：真实机位越轴（第 3、5 卡）、黑板/字幕读得清的主观验收、FCPXML 模式及实机导入、连续有声回放、Krita/Win11/NVENC 真机、整集与性能棘轮、制品留存。第 1 帧段黑板投影与字幕像素检查不是实机双遍回放。
- **验收口径：2026-12-18 10:40 JST，仓主同意按本轮机器量化证据收口与封存，原生两遍带声视听及官方 FCPXML 1.9 DTD 校验待本机终审补验。** 官方 Apple 1.9 DTD 未取得可信固定拷贝，未实际验证；macOS/Windows 非编导入、桌面 Krita、Windows 11/RTX5070 以及 G21 同机 24 次双模棘轮未验。只交合成、未使用付费 API，没有 main 或 G18 修改。最终报告分支以各自精确 SHA 的实际门禁为准。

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

# Bunko Illustrator · 潮路文库轻小说原画与双模插画装帧插件

面向 **Antigravity** 的日本轻小说角色原画设定（Character & Prop Sheets）、黑白网点/全彩 CG 双模剧情插画与文库封面装帧插件。

- **上层无缝对接**：本地小说创作工作区（自动读取 `projects/<book>/bible/` 角色设定编译 `visual_dna.json`，产出资产自动回写 `publish_volXX.json` 交由 `volume_publisher.py` 织入 EPUB 3.0 文库本与连载分话包）；
- **协议互通**：从本地 `dsh-plugin-comfy-scratch` 动态提取双语词库和模型绑定。每次编译输出可审阅的 `.csrecipe.json` 及原生 Comfy 图，遵守 RX 9070 XT 单遍采样与分块解码限制。离线仅生成任务包，不自动委托其他服务出图。
- **许可协议**：本软件基于 [PolyForm Noncommercial License 1.0.0](./LICENSE) 免费仅供个人与非商业使用（严禁任何闲鱼/淘宝售卖或付费整合包捆绑），第三方依赖与创作者产出豁免见 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)。

详见 [PROJECT_RULES.md](./PROJECT_RULES.md) 与 [PROGRESS.md](./PROGRESS.md)。

## v0.2.0 从校验到出图

在仓库根目录安装 `requirements.txt` 依赖，运行 `python -B scripts/check_portable.py`。以下命令在 `skills/bunko-illustrate/` 目录执行：

```console
python scripts/dna_compiler.py validate --dna ../../schemas/visual_dna.v2_akane_example.json
python scripts/dna_compiler.py ingest-card --dna ../../schemas/visual_dna.example_book01.json --card iris.character-card.json --out next.json
python scripts/dna_compiler.py export-card --dna next.json --character iris --public-only --out public.character-card.json
python scripts/comfy_runner.py run --offline --dna next.json --shot-id iris --characters iris --engine noobai --output-dir out --workflow-dir jobs
python scripts/mono_halftone.py hand-guides --out-dir guides
python scripts/mono_halftone.py process --input art.png --style-mode dual --format png --halftone --csp-finish --output-base out/plate
```

示例假设已准备好角色卡和原画。对外仅分享 `--public-only` 的角色卡；默认封装还包含私有的单角色回写记录。`--style-lib` 只接受本地 JSON，不要将外部库或其派生产物放进仓库。`--paper-roi x0 y0 x1 y1` 可校验输出像素范围内的纸白是否均匀。

### 离线与 L4

解压 `jobs/iris.colab-l4.zip`。先运行 `python -B run_comfy.py` 查看清单及输入图文件名，自备已审核的 ComfyUI、模型、节点与授权素材。确认后，在已运行的本地实例使用 `--submit`，或在已配置 L4 环境运行 `python -B run_comfy.py --submit --launch-local /content/ComfyUI`。该命令只启动本次任务使用的回环服务，不安装依赖或自动开公网隧道。

多人 V-Pred 任务的原生图使用 AttentionCouplePPM 分区；便携积木配方通过第二路文字保留位置，分区说明积木保持断开，不等同于空间遮罩。仅在审阅本地插件版本之后，才可为 `--launch-local` 显式添加 `--patch-ppm`。兼容修改仅针对已识别的 Schema，备份后在任务结束时还原。

低于 8 GiB 时，若检测到本机 Muse 工作进程，则仅对声明 `free_if_idle` 的版本发起显存礼让请求；忙碌状态停止提交。详见 [技能操作说明](skills/bunko-illustrate/SKILL.md)。

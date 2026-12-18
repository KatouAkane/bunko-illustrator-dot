# 茜色文库 · 日本轻小说插画风格与混调配方永久专库

本目录持久化存放日轻文库样板及后续书目的 **3 大独立日轻画风基准 (`S1~S3`) + 4 套进阶混调配方 (`H1~H4`)**，与 **Comfy 积木工坊 (`comfy-scratch`)** 自定义预设卡片库双向对齐。

- 核心真值文件：[jp_bunko_style_library.json](./jp_bunko_style_library.json)

## 七套入库配方速览

| 配方 ID | 名称 | 核心底座与画师/权重配比 | 眼睛、勾线与青春气息特征 |
| :--- | :--- | :--- | :--- |
| **`S1_umimachi_airy_watercolor`** | **S1 · 海街透明水彩青春日轻风** | `NoobAI-XL V-Pred 1.0` · `U35 (0.58) × Fuumi (0.52) × Fly (0.28)` | 棕褐彩铅柔睫毛 + 多层次水润玻璃珠紫绀瞳 + 脸颊指尖海风淡粉血色，6.8头身 |
| **`S2_odo_campus_bunko`** | **S2 · 王道校园青春日轻风** | `NoobAI-XL Eps 1.1` · `Imigimuru 伊右群 (0.62) × Fly (0.46)` | 《败犬女主》系圆润灵动大眼 + 鲜亮发丝成束高光 + 清爽深棕细线，校园元气最强 |
| **`S3_cinematic_bungei_film`** | **S3 · 素淡文艺轻文学电影风** | `NoobAI-XL V-Pred 1.0` · `loundraw (0.64) × Hiten (0.42)` | 《胰脏》系柔光逆光空气感 + 极细淡铅笔破线 + 朦胧清透紫眸 |
| **`H1_watercolor_x_odo_eyes`** | **H1 · 海街水彩(60%)×王道日轻眼(40%)** | `NoobAI-XL Eps 1.1` · `U35 (0.52) × Imigimuru (0.46) × Fuumi (0.44)` | 兼得手绘透明水彩纸感与王道日轻少女清亮灵动大眼，零 V-Pred 焦黑线 |
| **`H2_lumina_to_noobai_dual_relay`** | **H2 · Neta-Lumina→NoobAI 双核接力** | `Neta-Lumina 1.0` 16通道起稿 → `NoobAI Eps 1.1 (denoise=0.48)` 水彩柔线 | 复刻 V6 母本封神链路：Gemma-2 自然少女手部演技与呼吸感 + 水彩彩铅罩染 |
| **`H3_opensource_watercolor_lora_fusion`** | **H3 · 开源日轻水彩 Style LoRA 加持版** | `NoobAI-XL Eps 1.1` + 开源水彩 `.safetensors` Style LoRA + `U35 × Imigimuru` | 强化真实湿边水彩水渍与纸面留白，同时锁住正宗日轻高一少女五官 |
| **`H4_trinity_bunko_equilibrium`** | **H4 · 三合一空气水彩均衡混调** | `NoobAI-XL V-Pred 1.0` · `U35 (0.48) × Imigimuru (0.42) × loundraw (0.34)` | 透明水彩 + 灵动日轻少女眼 + 晨光透发空气感黄金三角平衡 |

## 反韩漫与防崩手崩眼三条铁律

1. **严控 6.6～6.9 头身真 15 岁日轻少女比例**：严禁在负面词写 `big round eyes`，显式拉黑 `manhwa, webtoon, 8 heads tall, harsh black ink outline, sharp narrow slit eyes`。
2. **全身图强制执行 `1024×1024` 头部与双手独立高精二次重绘（2-Stage Crop-HiRes Detailer）**：杜绝全身单遍直出导致的 `12px` 糊眼与僵硬鹰爪手。
3. **正规角色 LoRA 训法**：严禁单张半身图硬切 15 块强炼；须先用选定画风产出并人工签收 10～12 张多视角无瑕金标母本后，再在 `L4` 训解耦多视角 Rank-32 角色 LoRA。

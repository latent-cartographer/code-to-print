---
name: code-to-print
description: >-
  End-to-end 3D printing production pipeline converting hand-drawn sketches, 2D concept art,
  orthographic turnarounds, text descriptions, or existing 3D meshes into print-ready Bambu Lab
  .3mf/.stl models with precision slicer/support profiles AND dual-aspect (16:9 + 9:16) pure 3D
  model showcase videos. Use whenever the user wants to turn an image, sketch, concept, or 3D file
  into a printable figure/prop/part for FDM 3D printing (especially Bambu Lab A1) and render a
  studio turntable showcase video of the model. Also use for splitting a figurine into
  printable parts, planning seams and print orientations, and fitting fixed pegs, dowels,
  magnets, movable ball joints, swivels and hinges. Compare joint designs for a model or printer,
  check collisions and generate matching fit coupons.
---

# Code-to-Print · 全模态 3D 打印与纯模展示片工作流

将任意输入（手绘草图、2D 概念图/彩图、已有四视图、现成 3D 文件或纯文字描述）通过**带硬质检门禁的工程化流水线**，稳定交付：
1. **可直接上机切片的高成功率 3D 模型包**（水密 `.3mf`/`.stl` + 定制布尔脚槽底座 + 拓竹 A1 精准切片支撑配置 + DFM 体检表与支撑涂画图）；
2. **横竖双画幅（`16:9` + `9:16`）纯模型整体效果展示视频**（聚焦雕塑本体展台光影与细节特写，**非流程讲解 PPT 视频**）。

> **全局依赖路径约定**：所有脚本均位于本 Skill 目录 `SKILL_DIR=~/.gemini/config/skills/code-to-print`；Python 脚本统一用 `uv run --project "$SKILL_DIR" python "$SKILL_DIR/scripts/..."` 执行，Node 渲染脚本直接从本 Skill 的 `node_modules/three` 加载，可在任意工作区零配置调用。

---

## 0. 输入路由器（Input Router）

先判断用户提供的素材类型，确定进入阶段：

| 输入类型 | 起始阶段 | 跳过阶段 | 特别处理 |
| :--- | :--- | :--- | :--- |
| **A. 纸面手绘图 / 拍照草图** | Stage 1 (`clean`) | 无 | 必须先去皱纸灰底噪 → 归一化纯白底 `1024×1024` |
| **B. 2D 概念图 / 插画 / 彩图** | Stage 1 (灰模化) | 去纸噪 | 单色手涂需求必须先“去色雕线”转为浅灰 GK 雕塑白模 |
| **C. 已有四视图拼图** | Stage 2 (`split`) | Stage 1 | 2D 连通域无损切分 + **必核左右朝向与混元槽位匹配** |
| **D. 已有 3D 文件** (`.glb/.obj/.stl/.3mf`) | Stage 4 (精修) | Stage 1–3 | 直接进几何修复、DFM 体检、定制底座、切片预设与视频 |
| **E. 纯文字描述** | Stage 1 (概念白模) | 去纸噪 | 先出正面浅灰雕塑主图确认造型，再出四视图 |

---

## 1. 端到端 7 阶段执行规程

### Stage 0 · 规格初始化（`print_spec.json`）
在当前项目目录建立 `inputs/ turnaround/ raw_3d/ outputs/ video/`，基于 [print_spec.schema.json](./templates/print_spec.schema.json) 确认核心参数（未指定则采用括号内默认值）：
- 打印机与喷嘴：`Bambu Lab A1`（`256×256×256 mm`、`0.4 mm` 喷嘴；精细微缩可选 `0.2 mm`）
- 上色方式：**无 AMS 单色哑光灰/骨白 PLA + 丙烯马克笔手涂**（决定必须走“浅灰白模 + `0.6–0.8 mm` 物理刻线槽”）
- 目标高度：`180 mm`（默认），底座公差 `+0.25 mm` XY / `2.2 mm` 深（缩放时**严禁同比缩放公差**）

### Stage 1 · 2D 预处理与雕塑灰模主视图
1. 若为纸面手绘，先执行去噪清洗：
   ```bash
   uv run --project ~/.gemini/config/skills/code-to-print python \
     ~/.gemini/config/skills/code-to-print/scripts/prep_and_split.py clean \
     inputs/sketch_raw.jpg -o inputs/sketch_clean_1024.png
   ```
   用 `read_file` 目视验收纯白背景与细线条完整性。
2. 按 [prompts_library.md](./references/prompts_library.md) 生成**纯浅灰哑光 ZBrush GK 雕塑主视图**（严格走外部 `chrome-devtools` MCP → ChatGPT，禁止擅切内置 `browser`；并遵循 [engine_routing.md](./references/engine_routing.md) 中的**低轮次批处理 `evaluate_script` 提速规范**，减少全量 `take_snapshot`）。
   - **强制解剖规范**：人物/生物类必须显式约束手部为 **4 根长指 + 1 根位置更低、明显更短、向内对生的大拇指**，严禁 5 根等长平行指；所有细爪/细刃必须有实体厚度。
   - **非阻塞效果图播报**：主视图生成并通过初步解剖自检后，**立即在进度播报中贴出 `turnaround/00_clay_hero.png` 路径/效果图供用户顺手审阅，同时后台不暂停、直接继续推进 Stage 2 与 Stage 3**（若用户中途叫停返工再切换修订，避免无谓等待）。

### Stage 2 · 正交四视图切分 + 硬门禁 Gate-1（解剖视觉审计）
1. 基于主视图生成横向 16:9 正交四视图（正 / 侧 / 背 / 侧，统一站姿、无文字无阴影、脚底同基准线）。
2. 自动连通域切分 + 等比缩放 + 统一基线对齐：
   ```bash
   uv run --project ~/.gemini/config/skills/code-to-print python \
     ~/.gemini/config/skills/code-to-print/scripts/prep_and_split.py split \
     turnaround/sheet.png -o turnaround/
   ```
3. **【硬门禁 Gate-1 · 严禁跳过】** 生成 `2.5×` 局部解剖质检拼图（左手、右手、面部、双脚）：
   ```bash
   uv run --project ~/.gemini/config/skills/code-to-print python \
     ~/.gemini/config/skills/code-to-print/scripts/prep_and_split.py anatomy-qa \
     turnaround/00_clay_hero.png -o turnaround/anatomy_qa_grid.png
   ```
   按 [qa_checklists.md](./references/qa_checklists.md) 用 `read_file` 逐项核对 `views_preview.png` 与 `anatomy_qa_grid.png`：
   - 若发现拇指错位、多指/等长指、左右侧视不一致或脚底悬空，**必须立即局部重绘修复，严禁消耗 3D 生成额度**。

### Stage 3 · 多视图 3D 高模重建
按 [engine_routing.md](./references/engine_routing.md) 执行（默认优先外部 Chrome MCP → **腾讯混元 3D V3.6** 多视图高模）：
- **左右槽位防反铁律**：对照混元 3D 弹窗小鲸鱼图标——`上传左图` 必须传**人物面朝画面左侧 `←`** 的侧视图，`上传右图` 必须传**人物面朝画面右侧 `→`** 的侧视图（以实际图面朝向为准，切勿盲信文件名）。
- **参数**：模型 `V3.6`、面数 `500k`（FDM 黄金精度）；单色打印手涂**关闭「纹理生成」**保极致几何刻线（若需 360° 彩色涂装参考图或彩模展示片，可另跑一版开启 PBR 纹理）。
- 导出 `.glb` 保存至 `raw_3d/`。

### Stage 4 · 几何精修、定制底座与硬门禁 Gate-2（DFM 体检）
运行 [master_for_print.py](./scripts/master_for_print.py)：
```bash
uv run --project ~/.gemini/config/skills/code-to-print python \
  ~/.gemini/config/skills/code-to-print/scripts/master_for_print.py \
  raw_3d/model_raw.glb --out-dir outputs/ --height 180
```
自动完成：
- Y-up → Z-up 翻正、双脚调平检查（要求 `≤ 0.05 mm`）、水密流形校验（非水密时自动体素重构；细爪偏细可加 `--reinforce-thin` 选择性仅加厚薄弱尖端）；
- 纯代码生成贴合站姿的**倒角底座 + 锁定 `+0.25 mm` 公差的布尔脚槽**；
- 输出：分体手涂版 `*_separate_for_painting.3mf`、一体融合版 `*_merged_onepiece.3mf`、独立 `.stl`、视频用平滑法线 `.glb` + 硬法线底座 `.glb`、以及 `qa_contact_sheet.png`（6 视图 + 悬垂热力图 + 底部支撑涂画指引）和 `dfm_report.json`。
- **【硬门禁 Gate-2】** 用 `read_file` 目视验收 `qa_contact_sheet.png` 与 `dfm_report.json`（确认正面朝向底座前徽、水密 `True`、成型尺寸不超 `256³ mm`、悬垂红区合理）。

### Stage 4.5 · 分件与装配（按需）

**自适应选型 V4.0**。需要自动比较接头或按打印条件选择可动结构时，按[选型说明](./references/adaptive.md)运行 `scripts/split_for_print.py INPUT.stl --adaptive --preview --out-dir REVIEW`。检查 `selection.html` 的候选、跳过项和失败原因。根据用户约束传 `--preferences` 重算，去掉 `--preview` 并使用新目录导出。复核整模运动与首层，附选型依据和匹配的试配盘。承重分只做比较，记录实测来源，不承诺实物持姿。

**活动关节 V3.0**。需要按既定规则分配颈球和膝铰链时，按[活动关节指南](./references/articulation.md)处理。先运行 `scripts/split_for_print.py INPUT.stl --articulate --preview --out-dir REVIEW`，检查关节剖面、活动范围和回退原因，再以 `--plan REVIEW/plan.json` 导出。腰部默认固定，需要时加 `--waist-ball`。附对应试件、五金清单和支撑提示。明确区分数字碰撞检查、估算重力矩和实物保持力矩。

**固定装配 V2.0**。用户要求固定分件或装配时，按 [装配指南](./references/assembly.md) 对定尺后的单实体毫米制 Z-up STL 操作。站姿人形用 `scripts/split_for_print.py INPUT.stl --auto --out-dir NEW_DIR`，先看方案可加 `--preview`。按需选膝部或磁吸。检查合模图、跳过部位、贴床和接头剖面。自定义切面或非人形使用 `--plan`。禁止对分件单独定尺。交付分件、装配说明和试配建议，说明未验证的支撑和实物公差。

### Stage 5 · 异机切片精准交付包（Bambu Lab A1）
因切片在另一台电脑执行，不依赖本机切片器 CLI，必须随交付物一并提供：
1. 可直接在 Bambu Studio / OrcaSlicer 通过 `文件 → 导入 → 导入配置` 加载的工艺预设：[bambu_a1_figurine_04mm_process.json](./templates/bambu_a1_figurine_04mm_process.json)（以及 `0.2 mm` 精细版 [bambu_a1_figurine_02mm_process.json](./templates/bambu_a1_figurine_02mm_process.json)）；
2. 参照 [slicer_profiles_bambu.md](./references/slicer_profiles_bambu.md) 为本次模型生成一份**针对性切片与支撑指引**（含推荐后仰倾角 `15°–25°`、悬空指尖手动点涂 Enforcer 位置、面部/胸徽 Blocker 位置、顶部 Z 距 `0.16 mm`、最小层时间 `≥ 8s` 与 `0.4 mm` Z-Hop）。

### Stage 6 · 纯模型整体效果展示视频（`16:9` + `9:16` 双画幅）
按 [showcase_video_spec.md](./references/showcase_video_spec.md) 渲染**纯模型展台效果片**（绝不堆砌流程 PPT 文案）：
1. 合成极简展馆氛围立体声配乐（48kHz）：
   ```bash
   node ~/.gemini/config/skills/code-to-print/scripts/synth_showcase_audio.mjs \
     --out video/audio/ --duration 18
   ```
2. **先出关键帧预览做视觉 QA**：
   ```bash
   node ~/.gemini/config/skills/code-to-print/scripts/render_model_showcase.mjs \
     --figure outputs/video_figure.glb --base outputs/video_base.glb \
     --title "MODEL NAME" --meta "180 mm / 500,000 TRIANGLES" \
     --audio video/audio/soundtrack.wav --out-dir video/out/ \
     --aspect both --preview
   ```
   用 `read_file` 验收 `contact_sheet_16x9.png` 与 `contact_sheet_9x16.png`（检查裁切、布光、文字安全区）。
3. 验收通过后渲染横竖双版 1080p30 电影母版（`-14 LUFS`, H.264 High, `yuv420p`）：
   ```bash
   node ~/.gemini/config/skills/code-to-print/scripts/render_model_showcase.mjs \
     --figure outputs/video_figure.glb --base outputs/video_base.glb \
     --title "MODEL NAME" --meta "180 mm / 500,000 TRIANGLES" \
     --audio video/audio/soundtrack.wav --out-dir video/out/ \
     --aspect both --full
   ```

---

## 2. 交付完成标准（Definition of Done）
每次执行完毕，必须以清晰表格向用户交付并附带可点击路径：
1. **打印模型包**：分体手涂 `.3mf`、一体融合 `.3mf`、独立 `.stl`、DFM 质检图 `qa_contact_sheet.png`；
2. **异机切片包**：对应喷嘴的 Bambu Studio 预设 JSON + 针对本模型的倾角/支撑涂画要点；
3. **纯模型展示视频（双画幅）**：`16:9` 横屏 MP4 + `9:16` 竖屏 MP4（均通过 `ffprobe` 校验音画轨与时长）。

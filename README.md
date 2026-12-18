# Code-to-Print V4.6.0

[4.3 自动重切](references/workflow43.md) · [旧项目复核](references/workflow42.md) · [基础操作](references/workflow41.md) · [使用说明](SKILL.md) · [关节实测](references/holding_v41.md)

从本地模型生成可核验的打印候选、关节方案、切片证据与可选展示视频。本版从 4.5.0 独立升级。活动关节的机械参数、材料与切片预设沿用上版。

## 4.6 最终装配与验证

[最终验收指南](references/workflow46.md) · [持姿记录与回填](references/holding_v46.md)

- 对最终件分别核对中立与目标姿态。独立站立存疑时标记待复核。脚槽装入检查单列。
- 根据运动跨度加密轨迹采样，统计首碰零件，并在可行时提供复测过的单关节避让示例。示例不计入原通过数。
- 用最终工程、销组、实际工艺、负载和协议区分实测记录。新补打检查旧盘床面和部件工艺，保留站立风险提示。
- 完成数字检查后仍需实打。打印候选始终保留 `production_ready=false`。

## 4.5 新增制造检查

[自动接头优化、最终工程复装与补打指南](references/workflow45.md)　·　[Skill 入口](SKILL.md)

对 A1 可动件按局部结构调整孔顶、弹片及销组。检查最终切片中四瓣和弹片能否分开，按装配坐标回读 3MF，再测姿态和脚槽。优先在 delivery 中找最终工程。旧版本的中间盘仍保留作比较。仅在实际提供本地切片器且切片通过后给出路径结论。几何、切片、实物分别验收。

## 从原图到可核验成品

[原图工作流](references/workflow44.md) · [本地三维重建](references/local.md) · [选择引擎](references/engine_routing.md) · [检查清单](references/qa_checklists.md)

在源码根目录安装依赖，输入和输出目录选在项目区。先核实实际调用的版本。

```sh
uv sync --python 3.11 --frozen
./ctp doctor
./ctp run /path/to/original.png --goals auto --out-dir /path/to/intake
```

逐阶段使用本轮原图、视觉观察、灰模、四视图和重建网格。CLI 生成检查项并校验输入哈希，视觉助手执行观察和选择允许的引擎。详见原图工作流。若输入是现成模型，可直接跳到制造阶段。

```sh
./ctp run /path/to/model.glb --goals auto --out-dir /path/to/new_kit
./ctp verify /path/to/new_kit --deep
```

- 自动模式拒绝手动参数和旧盘。形体、截面、支点和支撑面决定分件范围。原图路线还要通过多角度检查和最终复装复核。
- 组合任务记录每项结果，保留可用的部分。加上 `--studio` 和实际 Bambu Studio 可执行文件路径才会进行切片。打印候选需要实物试配。
- 本地 MLX 重建另装 `--extra local` 并准备匹配的公开权重。源码包不包含用户照片、引擎账号、模型权重或预设的角色坐标。

## 保留的 V4.3 可动流程

```sh
./ctp run model.glb --goals motion --out-dir new_kit
./ctp verify new_kit --deep
```

- 只输入原始模型即可从本次母模解算球面分界，按关节组合候选。遇到姿态回退，定位关节链、重新选择球心与边界并复验整模。自动重切需要 C++17。
- 原位、动作、外观偏差和冲突复核记录随项目保存。打开 new_kit/index.html。通过后优先使用 revision/parts 和 revision/plates。未做切片时只有选用几何。不能据此承诺实物摩擦、强度与持姿。
- 用 --seams require 要求通过重切。用 --seams screen 单独比较基础套件。旧盘补打继续采用显式配方与旧盘验真流程。

## 保留的 V4.2 功能

- 比较母模、旧件和候选分件的局部后退、前凸、新增轮廓，按原轮廓与球面重新选切口。
- 按旧姿态逐样本复测，跟踪轴心、手掌轨迹、装配路径和负载。以实际旧 3MF 复查补打与复用件。
- 按对象回读原生 A1 工程和实际层高。生成整套、补打、通用与同向试件、可选独立脚槽底座。
- 持姿表分开记录扣入、旋转、松手即落、磨合与长时间漂移。用本盘路径同步喷嘴特写，独立校验成片与声轨。
- 新版命令、参数边界、实测和完整案例见 [4.2 复核流程](references/workflow42.md)。示例仅包含配置，需自行提供对应模型和旧工程。

## 核心特性 / Highlights

- 原图与四视图档案记录特征、遮挡推定、分支、落点与复核证据。可从文本概念、现有网格等阶段接入并记录实际起点。
- **[自适应关节选型 V4.1](./references/adaptive.md)** 对同一部位构建球关节、防脱转轴、螺钉铰链和固定接头，检查实际装配、转动和打印条件，按偏好给出排名。附离线对照页、逐项淘汰原因和对应试配盘。
- **[可动关节 V3.0](./references/articulation.md)** 把合适的颈部改成四瓣球窝，双膝改成 M2 铰链，腰部可选球关节。可生成试配块、测算各轴活动范围、检查组合姿势并记录实测保持力矩。
- **[自动分件与固定装配 V2.0](./references/assembly.md)** 从站姿人形整模寻找腰、颈、腕和可选膝部切面，选择接头和打印朝向。支持预览、修改、导出 STL 与分盘 3MF，并保留 V1 手动方案。
- 二维局部图按主体类型和轮廓变化。三维阶段重查尾根、肢端、面部、接地和原始造型。STL 复装后按十个共用投影和十二格图复核。
- Bambu Studio 适配器检查实际切片、首层、对象、平台边界、消耗量与分件层高。视频与渲染为可选步骤。

---

## 目录结构 / Repository Layout

```text
code-to-print/
├── SKILL.md                                    # 主工作流编排（Antigravity 入口）
├── pyproject.toml                              # Python 3.11 几何与图像处理依赖（uv 管理）
├── package.json                                # Three.js 本地渲染依赖（零外部硬编码）
├── references/
│   ├── adaptive.md                             # V4 自动选型、偏好和评分解释
│   ├── articulation.md                         # V3 活动关节、运动检查与试印
│   ├── assembly.md                             # V1 手工及 V2 自动固定装配
│   ├── prompts_library.md                      # 雕塑灰模 / 四视图 / 局部修手 工业提示词库
│   ├── engine_routing.md                       # 授权范围和引擎选择
│   ├── slicer_profiles_bambu.md                # Bambu Lab A1 细手指防瑕疵切片与支撑涂画实战指南
│   ├── qa_checklists.md                        # 原图至试印的复核清单
│   └── showcase_video_spec.md                  # 16:9 + 9:16 纯模型展示片分镜与母带标准
├── templates/
│   ├── print_spec.schema.json                  # 项目规格 Schema
│   ├── bambu_a1_figurine_04mm_process.json     # Bambu Studio 可导入预设（0.4mm 喷嘴）
│   └── bambu_a1_figurine_02mm_process.json     # Bambu Studio 可导入预设（0.2mm 喷嘴）
└── scripts/
    ├── prep_and_split.py                       # 手绘去噪 clean / 连通域四视图 split / 解剖质检 anatomy-qa
    ├── split_for_print.py                      # 分件、关节和分盘 3MF
    ├── master_for_print.py                     # 翻正/修模/布尔底座/DFM报告/质检表/视频GLB导出
    ├── synth_showcase_audio.mjs                # 48kHz 立体声极简展馆氛围配乐 + 帧同步时间轴
    └── render_model_showcase.mjs               # Three.js WebGL2 + Headless Chrome Metal GPU 双画幅渲染器
```

---

## 安装与环境初始化 / Installation

```bash
# 在 V4.6 源码根目录执行
uv sync --frozen --python 3.11
npm ci --omit=dev
./ctp doctor
```

### 环境要求 / Prerequisites
- macOS（本地重建需要 Apple Silicon）
- `uv` + Python 3.11+
- 可选视频需要 `node` 20+
- 可选视频需要 `ffmpeg` / `ffprobe`
- Google Chrome（用于无头 Metal WebGL2 渲染及可选外部 Chrome DevTools MCP 联动）

---

## 独立脚本速查 / CLI Quickstart

```bash
SKILL="$(pwd -P)"

# 1. 手绘草图去纸噪归一化
"$SKILL/.venv/bin/python" "$SKILL/scripts/prep_and_split.py" clean \
  inputs/sketch_raw.jpg -o inputs/sketch_clean_1024.png

# 2. 四视图连通域切分 + 统一基线
"$SKILL/.venv/bin/python" "$SKILL/scripts/prep_and_split.py" split \
  turnaround/sheet.png -o turnaround/split/

# 3. Gate-1：局部解剖显微镜（查大拇指/肢端、面部和支点）
"$SKILL/.venv/bin/python" "$SKILL/scripts/prep_and_split.py" anatomy-qa \
  turnaround/00_clay_hero.png -o turnaround/anatomy_qa_grid.png

# 4. Gate-2：3D 几何精修 + 定制脚槽底座 + DFM 体检 + 自动打包切片预设 + 视频用 GLB
"$SKILL/.venv/bin/python" "$SKILL/scripts/master_for_print.py" \
  raw_3d/model_raw.glb --out-dir outputs/ --height 180 --name "Belial"

# 4.5. 按需自动分件，替换成实际定尺文件名。先看方案可加 --preview
"$SKILL/.venv/bin/python" "$SKILL/scripts/split_for_print.py" \
  outputs/figure.stl --auto --out-dir outputs/assembly

# 5. Gate-3：生成配乐 + 双画幅纯模型展示片预览与成片
node "$SKILL/scripts/synth_showcase_audio.mjs" --out video/audio/ --duration 18
node "$SKILL/scripts/render_model_showcase.mjs" \
  --figure outputs/video_figure.glb --base outputs/video_base.glb \
  --meta-json outputs/video_meta.json \
  --title "ULTRAMAN BELIAL" \
  --audio video/audio/soundtrack.wav --out-dir video/out/ \
  --aspect both --preview
node "$SKILL/scripts/render_model_showcase.mjs" \
  --figure outputs/video_figure.glb --base outputs/video_base.glb \
  --meta-json outputs/video_meta.json \
  --title "ULTRAMAN BELIAL" \
  --audio video/audio/soundtrack.wav --out-dir video/out/ \
  --aspect both --full
```

---

## 可选的 Stage 4.5 分件与装配

### 自动比较方案 · V4.1

输入定尺后的单实体 STL，毫米制、Z 轴朝上。在项目根目录运行以下命令。使用新输出路径。

```bash
./.venv/bin/python scripts/split_for_print.py figure.stl --adaptive --preview --out-dir review
./.venv/bin/python scripts/split_for_print.py figure.stl --adaptive --step-deg 1 --out-dir kit
```

先打开 `review/selection.html` 试调权重。若下载了偏好，在第二条命令加入 `--preferences preferences-v4.json` 重新选型。正式件前先看 `kit/motion.md` 和 `kit/fit/fit.md`，按需打印试配盘。全固定方案无活动试件。材料、喷嘴、五金限制、目标角度和实测力矩见[选型说明](./references/adaptive.md)。

### 指定活动结构 · V3.0

在仓库根目录运行以下命令。整模使用定尺后的单实体 STL，毫米制、Z 轴朝上。分件前先看 `motion_preview.png` 和 `motion.md`，确认各处的转轴、跳过或保留固定的部位及贴床风险。输出目录须为新路径。

```bash
./.venv/bin/python scripts/split_for_print.py --joint-test ball --out-dir fit-neck
./.venv/bin/python scripts/split_for_print.py --joint-test hinge --out-dir fit-knee
./.venv/bin/python scripts/split_for_print.py outputs/figure.stl --articulate --step-deg 1 --preview --out-dir review
./.venv/bin/python scripts/split_for_print.py outputs/figure.stl --plan review/plan.json --out-dir articulated
```

腰部默认固定，需要活动腰时在预览命令加 `--waist-ball`，试配用 `--joint-test waist`。可直接在 Stage 4 使用 `--assembly-articulate`。分盘 3MF 不含螺钉等外购件或支撑。`pose.glb` 用于查看静态姿势。活动范围为离散几何检查结果，能否保持姿势需用同材质试印件验证。尺寸、公差、五金和自定义姿势见[活动关节指南](./references/articulation.md)。

### 固定模型

在仓库根目录用内置试配块验证四种接头。保持 100% 比例，先检查切片中的孔口，再决定是否调整间隙。

```bash
./.venv/bin/python scripts/split_for_print.py --coupon --out-dir demo-fit
./.venv/bin/python -m unittest discover -s tests -v
```

处理自己的模型时，按[装配指南](./references/assembly.md)确定切面和接头，在 Stage 4 命令中加入 `--assembly-plan plan.json`。也可直接向 `scripts/split_for_print.py` 提供定尺后的单实体 STL。V1 需要提供切点与方向，保留原有整模和底座输出。

## License

[Tencent Hunyuan 3D 2.0 license](references/third_party/Hunyuan3D-2-LICENSE.txt) · [Notice](references/third_party/Notice.txt)

Personal & non-commercial research/maker workflow. Please respect third-party IP when creating fan-art figures.

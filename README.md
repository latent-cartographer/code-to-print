# Code-to-Print · Antigravity Skill

> **全模态输入（手绘图 / 2D 概念图 / 四视图 / 现成 3D / 纯文字描述）→ 高成功率 3D 打印模型包（`.3mf`/`.stl` + 拓竹 A1 精准切片支撑配置）+ 横竖双画幅（`16:9` + `9:16`）纯模型展台展示视频**

[![Antigravity Skill](https://img.shields.io/badge/Antigravity-Global%20Skill-blue)](./SKILL.md)
[![Bambu Lab A1](https://img.shields.io/badge/FDM-Bambu%20Lab%20A1-00ae42)](./references/slicer_profiles_bambu.md)
[![Dual Aspect Video](https://img.shields.io/badge/Showcase-16%3A9%20%2B%209%3A16-e82a34)](./references/showcase_video_spec.md)

---

## 核心特性 / Highlights

- **全模态智能路由（Input Router）**：自动识别纸面手绘草图、2D 彩图/概念图、四视图设定稿、现成 `.glb/.stl/.obj` 或纯文字描述，精准切入对应阶段，不浪费算力与时间。
- **[自适应关节选型 V4.0](./references/adaptive.md)** 对同一部位构建球关节、防脱转轴、螺钉铰链和固定接头，检查实际装配、转动和打印条件，按偏好给出排名。附离线对照页、逐项淘汰原因和对应试配盘。
- **[可动关节 V3.0](./references/articulation.md)** 把合适的颈部改成四瓣球窝，双膝改成 M2 铰链，腰部可选球关节。可生成试配块、测算各轴活动范围、检查组合姿势并记录实测保持力矩。
- **[自动分件与固定装配 V2.0](./references/assembly.md)** 从站姿人形整模寻找腰、颈、腕和可选膝部切面，选择接头和打印朝向。支持预览、修改、导出 STL 与分盘 3MF，并保留 V1 手动方案。
- **物理打印踩坑沉淀的 3 道硬门禁（QA Gates）**：
  - **Gate-1（`anatomy-qa` 解剖显微镜）**：在进入 3D 重建前自动生成 `2.5×` 头雕 / 左手 / 右手 / 双脚特写质检表，根治 AI 常见“五根等长手指 / 缺对生大拇指 / 左右侧视朝向反”问题；
  - **Gate-2（DFM 体检 + 定制脚槽底座）**：自动 Y-up → Z-up 翻正、双脚落差检测、水密流形修复、`manifold3d` 精确 `+0.25 mm` 公差布尔脚槽底座、6 视图 + 悬垂热力图质检表；
  - **Gate-3（视频关键帧视觉 QA）**：全量渲染前自动输出 `16:9` + `9:16` 关键帧预览图，确认构图、裁切、安全区与光影后再跑电影母版。
- **异机切片精准交付（Bambu Lab A1 实战预设）**：附带可直接导入 Bambu Studio / OrcaSlicer 的 `0.4 mm` 与 `0.2 mm` 精细手办树状支撑工艺预设（`tree_slim` + `30°` + `Top Z 0.16mm` + 悬垂降速 `20/10 mm/s` + 最小层时间 `≥8s`）。
- **纯模型双画幅展示视频（Pure Model Showcase）**：不堆砌流程 PPT，专注雕塑本体——平滑法线屏幕空间曲率刻线增强 + 硬边倒角底座 + 自适应包围盒运镜，一次输出 `1920×1080 (16:9)` 与 `1080×1920 (9:16)` 1080p30 `-14 LUFS` 成片。

---

## 目录结构 / Repository Layout

```text
code-to-print/
├── SKILL.md                                    # 主工作流编排（Antigravity 自动发现入口）
├── pyproject.toml                              # Python 3.11 几何与图像处理依赖（uv 管理）
├── package.json                                # Three.js 本地渲染依赖（零外部硬编码）
├── references/
│   ├── adaptive.md                             # V4 自动选型、偏好和评分解释
│   ├── articulation.md                         # V3 活动关节、运动检查与试印
│   ├── assembly.md                             # V1 手工及 V2 自动固定装配
│   ├── prompts_library.md                      # 雕塑灰模 / 四视图 / 局部修手 工业提示词库
│   ├── engine_routing.md                       # 外部 Chrome MCP (ChatGPT + 混元3D V3.6) 路由手册
│   ├── slicer_profiles_bambu.md                # Bambu Lab A1 细手指防瑕疵切片与支撑涂画实战指南
│   ├── qa_checklists.md                        # Gate-1 / Gate-2 / Gate-3 硬质检清单
│   └── showcase_video_spec.md                  # 16:9 + 9:16 纯模型展示片分镜与母带标准
├── templates/
│   ├── print_spec.schema.json                  # 项目规格 Schema
│   ├── bambu_a1_figurine_04mm_process.json     # Bambu Studio 可导入预设（0.4mm 喷嘴）
│   └── bambu_a1_figurine_02mm_process.json     # Bambu Studio 可导入预设（0.2mm 喷嘴）
└── scripts/
    ├── prep_and_split.py                       # 手绘去噪 clean / 连通域四视图 split / 2.5× 解剖质检 anatomy-qa
    ├── split_for_print.py                      # 分件、关节和分盘 3MF
    ├── master_for_print.py                     # 翻正/修模/布尔底座/DFM报告/质检表/视频GLB导出
    ├── synth_showcase_audio.mjs                # 48kHz 立体声极简展馆氛围配乐 + 帧同步时间轴
    └── render_model_showcase.mjs               # Three.js WebGL2 + Headless Chrome Metal GPU 双画幅渲染器
```

---

## 安装与环境初始化 / Installation

```bash
# 1. 克隆到 Antigravity 全局 Skills 目录
git clone --branch feat/assembly-v4 https://github.com/latent-cartographer/code-to-print.git \
  ~/.gemini/config/skills/code-to-print

# 2. 初始化独立 Python 与 Node 依赖（仅需执行一次）
cd ~/.gemini/config/skills/code-to-print
uv sync --python 3.11
npm install --omit=dev
```

### 环境要求 / Prerequisites
- macOS（推荐 Apple Silicon，利用 Chrome Metal GPU 实现 ~50+ fps 500k 高模离线渲染）
- `uv` + Python 3.11+
- `node` 20+
- `ffmpeg` / `ffprobe`
- Google Chrome（用于无头 Metal WebGL2 渲染及可选外部 Chrome DevTools MCP 联动）

---

## 独立脚本速查 / CLI Quickstart

```bash
SKILL=~/.gemini/config/skills/code-to-print

# 1. 手绘草图去纸噪归一化
uv run --project "$SKILL" python "$SKILL/scripts/prep_and_split.py" clean \
  inputs/sketch_raw.jpg -o inputs/sketch_clean_1024.png

# 2. 四视图连通域切分 + 统一基线
uv run --project "$SKILL" python "$SKILL/scripts/prep_and_split.py" split \
  turnaround/sheet.png -o turnaround/

# 3. Gate-1：2.5× 局部解剖显微镜（查大拇指/手指/面部/双脚）
uv run --project "$SKILL" python "$SKILL/scripts/prep_and_split.py" anatomy-qa \
  turnaround/00_clay_hero.png -o turnaround/anatomy_qa_grid.png

# 4. Gate-2：3D 几何精修 + 定制脚槽底座 + DFM 体检 + 自动打包切片预设 + 视频用 GLB
uv run --project "$SKILL" python "$SKILL/scripts/master_for_print.py" \
  raw_3d/model_raw.glb --out-dir outputs/ --height 180 --name "Belial"

# 4.5. 按需自动分件，替换成实际定尺文件名。先看方案可加 --preview
uv run --project "$SKILL" python "$SKILL/scripts/split_for_print.py" \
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

### 自动比较方案 · V4.0

输入定尺后的单实体 STL，毫米制、Z 轴朝上。在项目根目录运行以下命令。使用新输出路径。

```bash
uv run python scripts/split_for_print.py figure.stl --adaptive --preview --out-dir review
uv run python scripts/split_for_print.py figure.stl --adaptive --step-deg 1 --out-dir kit
```

先打开 `review/selection.html` 试调权重。若下载了偏好，在第二条命令加入 `--preferences preferences-v4.json` 重新选型。正式件前先看 `kit/motion.md` 和 `kit/fit/fit.md`，按需打印试配盘。全固定方案无活动试件。材料、喷嘴、五金限制、目标角度和实测力矩见[选型说明](./references/adaptive.md)。

### 指定活动结构 · V3.0

在仓库根目录运行以下命令。整模使用定尺后的单实体 STL，毫米制、Z 轴朝上。分件前先看 `motion_preview.png` 和 `motion.md`，确认各处的转轴、跳过或保留固定的部位及贴床风险。输出目录须为新路径。

```bash
uv run python scripts/split_for_print.py --joint-test ball --out-dir fit-neck
uv run python scripts/split_for_print.py --joint-test hinge --out-dir fit-knee
uv run python scripts/split_for_print.py outputs/figure.stl --articulate --step-deg 1 --preview --out-dir review
uv run python scripts/split_for_print.py outputs/figure.stl --plan review/plan.json --out-dir articulated
```

腰部默认固定，需要活动腰时在预览命令加 `--waist-ball`，试配用 `--joint-test waist`。可直接在 Stage 4 使用 `--assembly-articulate`。分盘 3MF 不含螺钉等外购件或支撑。`pose.glb` 用于查看静态姿势。活动范围为离散几何检查结果，能否保持姿势需用同材质试印件验证。尺寸、公差、五金和自定义姿势见[活动关节指南](./references/articulation.md)。

### 固定模型

在仓库根目录用内置试配块验证四种接头。保持 100% 比例，先检查切片中的孔口，再决定是否调整间隙。

```bash
uv run python scripts/split_for_print.py --coupon --out-dir demo-fit
uv run python -m unittest discover -s tests -v
```

处理自己的模型时，按[装配指南](./references/assembly.md)确定切面和接头，在 Stage 4 命令中加入 `--assembly-plan plan.json`。也可直接向 `scripts/split_for_print.py` 提供定尺后的单实体 STL。V1 需要提供切点与方向，保留原有整模和底座输出。

## License

Personal & non-commercial research/maker workflow. Please respect third-party IP when creating fan-art figures.

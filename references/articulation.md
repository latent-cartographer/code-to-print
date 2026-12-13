# Stage 4.5 · 可动关节与试配 V3.0

V3 可在同一模型上混用球关节、螺钉铰链和[固定接头](assembly.md)。先试印关节，再预览整模。角度来自数字模型的离散碰撞检查。卡口能否压入、关节能否持姿、零件会不会开裂，都要靠实物验证。

## 先试配

在仓库根目录执行，每次选新输出目录。`--joint-test` 用内置试件替代输入 STL 和 `--articulate`，可配合同一试件的 V3 方案重试。

```bash
uv sync --python 3.11 --locked
uv run python scripts/split_for_print.py --joint-test ball  --out-dir fit-neck
uv run python scripts/split_for_print.py --joint-test waist --out-dir fit-waist
uv run python scripts/split_for_print.py --joint-test hinge --out-dir fit-knee
```

按 100% 比例切片 `plate_01.3mf`，沿用正式件的材料、喷嘴、层高和打印方向。查看逐层预览，避免支撑填死槽口或轴孔。清除残料后试装，记录松紧、回弹和反复转动后的变化。每次只改一个参数，勿靠缩放整件调间隙。

## 自动分件与回放

输入定尺后的单个封闭人物 STL，单位 mm，Z 向上，左右沿 X，两腿可分辨。先去掉底座和独立配件。对卧姿、连体造型或衣物遮挡的关节，按下节手工选切面。

```bash
# 在默认四个区域试切，腰部也尝试球关节
uv run python scripts/split_for_print.py figure.stl --articulate --waist-ball \
  --step-deg 1 --preview --out-dir review-v3

# 检查并按需编辑 plan.json，使用同一份 STL 完整导出
uv run python scripts/split_for_print.py figure.stl --plan review-v3/plan.json --out-dir kit-v3
```

自动模式沿用 V2 的切面定位，默认搜索 `waist neck wrists knees`。用 `--regions neck knees` 可只选颈部和膝部。颈部优先尝试 Ø6 球关节。空间紧张时会在原截面内重新寻找球心，最多偏移 2 mm，并尝试 Ø5.5 或将让位角减至 12°。按实际生成的颈部 options 修改球头试件方案后再试印。膝部尝试沿局部 X 轴转动的铰链。手腕和腰部默认固定，`--waist-ball` 需选中 `waist`，改为尝试 Ø10 球关节。

未找到合适切面的区域可能跳过，无法构造活动接头时尝试保留固定接头。核对实际采用的 `cuts`，在自动预览的 `motion_report.json` 里查 `skipped` 和 `fallback`。余量不足时优先移动切点，轴向受阻时调整 `x_axis` 并检查螺钉穿入空间。V3 至少需要一个活动关节，全固定请用 `--auto`。

从原始模型定尺时，可给 `master_for_print.py` 添加 `--assembly-articulate` 或 `--assembly-plan v3.json`。结果放入整模目录下的 `assembly/`。独立命令可用 `--bed-mm X Y Z` 覆盖默认的 256 × 256 × 256 mm，回放时再次指定。

| 输出 | 如何核对 |
|---|---|
| `plan.json` | 记录切面、接头、打印朝向、源文件 `source_sha256` 和采样步长 `step_deg`。回放时拒绝哈希不符的文件，重新定尺后应重新生成方案 |
| `motion_preview.png`、`motion.md` | 看合模、分件、剖面及单轴范围。每页最多三处关节，续页从 `motion_preview_02.png` 起。剖面中的金色表示五金件 |
| `pose_preview.png` | 原姿与组合姿势的正侧对照，金色标示外购件和定位销 |
| `motion_report.json`、`pose.glb` | 对照采样记录查看静态姿势。GLB 用于观察，勿拿去切片 |
| `assembly.json`、`assembly.md`、各件 STL、`plate_*.3mf` | 完整导出才有。按装配说明备件和组装。3MF 和 STL 选一套打印，在切片器里另设支撑和工艺 |

## 手工方案

把下面的 JSON 保存为 `v3.json`，可直接用于 `--joint-test ball --plan v3.json`。原点取自内置试件。用于人物时，请按定尺 STL 改写坐标与零件名，或复制自动生成的方案修改。

```json
{
  "version": 3,
  "min_wall_mm": 1.2,
  "step_deg": 1,
  "cuts": [
    {
      "parent": "body", "child": "tip",
      "origin_mm": [0, 0, 0], "normal": [0, 0, 1], "x_axis": [1, 0, 0],
      "joints": [{"type": "ball", "options": {"diameter_mm": 6, "radial_clearance_mm": 0.18}}]
    }
  ]
}
```

- 从 `body` 开始，按 `cuts` 顺序切分。每刀保留 `parent`，沿 `normal` 分出新命名的 `child`，后续可继续切任一件。切点 `origin_mm` 放在目标截面内部，避开其他连通轮廓和旧接口。
- 局部 Z 沿 `normal`，局部 X 为 `x_axis` 在切面上的投影方向，Y 为 Z 叉乘 X。铰链以切点为轴心，正角让子件从 +Z 转向 −Y。球心沿 +Z 偏移，实际转心见 `motion[].center_mm`。
- 每个活动切面只放一个 `ball` 或 `hinge`，尺寸写入 `options`。例如铰链写作 `{"type":"hinge","options":{"bore_mm":2.4,"side_gap_mm":0.25}}`。固定切面沿用 [V1 参数](assembly.md)，可放多个固定接头。
- `min_wall_mm` 只在顶层设置，默认 1.2。球关节允许 0.8–3，铰链上限 1.6，还要满足局部实体余量。可选 `expected_size_mm` 逐轴核对包围盒，允许误差 0.05 mm。`print_rotations_deg` 只改变打印摆放。

## 关节尺寸与装配

下表给出 `options` 的默认值和允许范围。除角度外，单位为 mm。

| 关节 | 参数 | 默认值 | 范围 | 作用 |
|---|---|---:|---|---|
| 球 | `diameter_mm` | 6 | 5–16 | 球头直径，自动腰球选 10 |
| 球 | `radial_clearance_mm` | 0.18 | 0.10–0.35 | 球窝单侧间隙，窝径为球径加两倍间隙 |
| 球 | `retention_mm` | 0.12 | 0.05–0.22 | 卡口单侧内收量，口径为球径减两倍内收量 |
| 球 | `relief_deg` | 17° | 5°–25° | 球颈周围的避让斜角，实际转角另查报告 |
| 铰链 | `bore_mm` | 2.4 | 2.2–2.6 | M2 螺钉通孔直径 |
| 铰链 | `side_gap_mm` | 0.25 | 0.15–0.35 | 舌片每侧的摩擦垫空间 |

### 球关节

母件带球头，子件带四瓣球窝。清理十字槽和环槽后沿轴线轻压。插入检查为卡口留出了弹性变形区，未模拟材料回弹。发白或卡住就停下，先查毛刺和封槽，再试减小内收量。容易脱出时检查卡口，压入后转动发涩时检查球窝间隙。持姿偏松可在球窝赤道相对两瓣内侧各贴一小片可压缩衬垫，避开卡口和槽口，含胶厚度从单侧间隙加 0.02 mm 试起。

### 铰链

母件是叉耳，子件是舌片。每处另备 M2×12 圆柱头螺钉一枚、M2 防松螺母一枚（高 ≤2.5）、Ø5×0.3 外平垫两片、Ø5 摩擦垫两片。垫片内径 2.2，摩擦垫厚度匹配 `side_gap_mm`。舌片两侧放摩擦垫，滑入叉耳对孔。螺钉套平垫，从局部 −X 向 +X 穿入，另一端加平垫和螺母。逐步调紧到既能持姿又能转动。卡滞先查轴孔、垫片和对中。

## 核对活动范围、姿势和持姿力矩

在 `motion_report.json` 查看原姿检查 `neutral` 和单轴范围 `motion[].axes`。每次只转动一个关节及其下游零件，其他关节保持原姿。铰链 X 搜索至 ±105°，球关节 X、Y 至 ±36°，Z 至 ±90°。`min_deg` 和 `max_deg` 是两侧最后通过的样点，`first_blocked` 记录首次干涉。到达搜索边界仍未碰撞时，机械极限未知。`--step-deg` 默认 3°，可选 1°–5°，采样间仍可能漏掉细小干涉。

`--pose` 读取按活动子件名分组的角度字典，单位为度。按局部 X、Y、Z 顺序旋转，未指定轴为零。各轴须在单轴范围内，程序再同步分步检查从原姿到目标的路径。组合碰撞时减小角度重试。未传姿势时自动尝试示例姿态，必要时退回原姿。实际采用的值见 `pose.angles_deg`。姿势检查不评估站立平衡，也不改变打印朝向。

用上面的试件方案检查一个组合姿势。将 JSON 直接保存为 `pose.json`。

```json
{"tip": {"X": 5, "Z": 12}}
```

```bash
uv run python scripts/split_for_print.py --joint-test ball --plan v3.json \
  --pose pose.json --out-dir fit-neck-02
```

`motion[].holding` 用实心密度 1.24 g/cm³ 估算下游打印件质量，按原姿重心和最不利重力方向估算 `gravity_bound_nmm`，不计外购五金、填充差异和衬垫。试件刚开始滑动时，取垂直于力臂的力（N）乘以力臂（mm），球关节取多方向中的较小值。把实测值写入方案顶层，例如 `"holding_nmm": {"tip": 8.5}`。`ratio` 为实测值除以估算值，未测时留空。比值低于 1 提示下垂风险，超过 1 也需检查不同姿势及反复转动后的松动。

# V4.1 · 自适应关节选型

把一个已定尺的单实体人形 STL 交给程序。采用毫米制，Z 朝上，左右沿 X，先去掉底座和独立配件。每次使用新输出目录。程序会比较同一部位的多种实际结构，保留选型记录、装配方案、最终运动检查和试配件。

## 从预览到切片

在项目根目录运行。首次使用执行 `uv sync --python 3.11 --locked`。

```bash
uv run python scripts/split_for_print.py figure.stl --adaptive --preview --out-dir review
uv run python scripts/split_for_print.py figure.stl --adaptive --step-deg 1 --out-dir kit
```

预览只生成报告、静态 GLB 和计划。完整导出会额外写入零件 STL、分盘 3MF、装配说明、回装检查和适用的试配盘。完整建模流程也可以用 `master_for_print.py INPUT --assembly-adaptive --out-dir NEW_DIR`。保留整模和原有 V1 至 V3 命令。

- **查看选型**。浏览器打开 `selection.html`。无需联网，可选择部位、改变权重、查看候选和下载偏好 JSON。页面只对本次可用的候选重新计分。切换部位或权重不会修改已导出的几何。图纸见 `selection.png`，每项分数与失败原因见 `selection.md` 和 `selection.json`。
- **查看最终装配**。打开 `motion.md`、`motion_preview.png`、`pose_preview.png` 和 `assembly.md`。组合姿势的轴角、采样、静止力矩与最不利方向力矩见 `motion_report.json`。用 `pose.glb` 查看姿势。打印时导入 `plate_01.3mf` 或各 STL，避免重复。
- **试配**。完整导出后先读 `physical_review.md`。按实际部位与打印方向验证时，查看 `local_fit/fit.md` 及对应盘。检查是否有试件因空间或几何问题被跳过。通用 `fit/` 盘按规格合并，适合快速筛查。全固定方案没有活动试件。3MF 只含几何，按实际材料检查首层、支撑和孔槽。所有零件保持 100% 比例。
- **检查姿态与实测记录**。用 `--stance biped`（默认双脚站立）、`stand`（支架展示）或 `handheld`（手持摆姿）说明工况。重心投影和双脚接触仅作几何筛查。活动关节还需对照 [保持力矩记录](holding_v41.md) 和 `holding_gate.json`。缺少匹配记录时仍可研究导出。

### 修改选择或复现结果

```bash
# 用偏好重算，重新检查每个候选及后续装配
uv run python scripts/split_for_print.py figure.stl --adaptive --preferences preferences-v4.json --out-dir revised

# 锁定已选几何，在同一份原始 STL 上回放，另行细查运动
uv run python scripts/split_for_print.py figure.stl --plan review/plan.json --step-deg 1 --out-dir replay

# 手动指定切面，对已验证的 V1 固定切面逐个比较接头
uv run python scripts/split_for_print.py figure.stl --adaptive --baseline fixed.json --out-dir custom
```

回放核对源文件 SHA-256，无需原偏好文件。只验证最终选定结构，不重新生成选型排名。自定义切面采用[固定方案格式](assembly.md)，可用于自动识别不可靠的造型。自定义关节以切面局部坐标为准，铰链使用局部 X，自动膝铰链将全局 X 投影到切面。传 `--pose pose.json` 指定必须达到的组合姿势，例如 `{"head": {"X": 10, "Z": 30}}`。自适应搜索先排除缺轴或超限的结构，再在整模上检查同步转动路径。已指定的姿势随 `requested_pose` 写入计划，回放可用 `--pose` 另行覆盖。未指定时生成示例姿势。详见[运动检查](articulation.md)。

## 候选库与识别范围

默认搜索腰、颈、独立伸出的上臂、手腕和膝盖。用 `--regions waist neck shoulders wrists knees` 选择其中一部分。算法依据连续截面、局部收窄、连通轮廓和尺寸，不读取角色名称。没有可靠切面的部位保留一体，见 `skipped`。无法识别站姿时可改用 `--baseline`。

| 结构 | 自由度 | 几何和装配检查 |
|---|---|---|
| 固定 | 0 | 沿用原始切面的 D 形榫、定位销或其他固定方案。手腕磁吸需显式传 `--magnet-hands` |
| 四瓣球窝 | 局部 X、Y、Z | 球径按部位尝试 5 至 10 mm，检查球杆、槽、卡口和球窝外壁。颈部可重找球心或减小让位角 |
| 防脱转轴 | 局部 Z | Ø4 至 8 mm 指轴头外径。四瓣轴头压入带环槽的盲孔。检查收拢通道和张开后的防脱重叠，手腕必要时沿前臂移动切面 |
| M2 摩擦铰链 | 局部 X | Ø2.4 mm 指通孔，检查叉耳、舌片及螺钉、垫片、螺母的装入空间。五金清单见装配说明 |

肩部先分离上臂，手腕归属上臂，肩部转动时整条手臂跟随。自动选型暂未覆盖屈肘、髋踝、双球连杆、棘轮和蝴蝶肩。开槽卡扣采用几何模型估计插入空间，未模拟应力或材料回弹。

## 控制取舍

`--profile` 支持以下四组权重。每项 0–100 分，总分为归一化加权和。权重是设计偏好，可自行修改。

| 预设 | 活动 | 承重 | 打印 | 接缝 | 装配 | 配合 |
|---|---:|---:|---:|---:|---:|---:|
| balanced 均衡 | 41 | 19 | 12 | 10 | 8 | 10 |
| mobility 活动优先 | 71 | 10 | 5 | 4 | 4 | 6 |
| printability 打印优先 | 13 | 12 | 31 | 7 | 17 | 20 |
| display 展示优先 | 5 | 25 | 10 | 37 | 10 | 13 |

偏好文件示例要求头部可动，优先转头，禁用螺钉和磁铁。

```json
{
  "profile": "balanced",
  "material": "PLA",
  "density_g_cm3": 1.24,
  "nozzle_mm": 0.4,
  "radial_clearance_mm": 0.18,
  "allow_hardware": false,
  "required": {"head": "moving"},
  "targets": {"head": {"Z": [-70, 70]}}
}
```

- `required` 指定子件 ID 对应的硬约束，可填 `fixed`、`moving` 或具体接头类型。没有这个子件或无解时停止并报告原因。使用 `--magnet-hands` 会要求已识别的手腕使用磁铁。禁用五金会排除铰链和磁吸。
- `targets` 是期望的局部单轴范围，区间须含零。每个轴按目标区间被覆盖的比例等权计分，多出的角度不补偿缺失的轴。完全不覆盖目标的活动结构淘汰。默认膝关节目标为 X 轴 0–90°，手腕为 Z 轴 ±60°。单轴角度达标不保证组合姿态可达。
- `weights` 可用六个非负数自定权重，依次是 `motion`、`load`、`printability`、`seam`、`assembly`、`fit`。须提供所有键且至少一项为正。自定义权重优先于预设。仅切换预设时删除 `weights`。
- `material` 可填 PLA、PETG、ABS 或 custom。内置密度仅为计算起点，使用 custom 必须输入密度。密度影响实心质量与重力矩，不推断韧性、收缩或层间强度。喷嘴范围 0.2–0.8 mm，球与转轴的单侧间隙范围 0.10–0.35 mm。按试印结果调整。
- `holding_evidence` 保存绑定到接头与工艺的实测值。旧 `holding_nmm` 按子件及候选 ID 记录参考值，回放计划中只按子件记录。旧值低于最终需求乘 `min_hold_ratio`（默认 1.2）会淘汰该候选，足够时仍待验证。新旧两种格式不可在同一候选上并用。见 [工艺与测量模板](holding_v41.md)。
- `search_budget` 控制搜索节点上限，默认取 24 和切面数三倍中的较大值。每次在已选前缀下比较一个新切面计一个节点。预算耗尽会报告 `feasibility unknown`，可提高预算、减少区域或收紧结构要求。候选全部失败才报告 `no feasible candidate`，范围仅限本次切面与候选库。

## 分数怎样得出

先检查装入路径、接口余量和原位干涉，再对通过者排序。临时大件可能在下一刀缩小，临时重心也会改变。按最终部件检查热床、运动范围、指定姿势和力矩。完整导出时还要回读 STL、3MF 和回装几何。相关检查失败会尝试下一组合，回退原因见 `selection.json` 中的 `backtracks`。预览不生成盘，不含文件回读验证。活动范围按指定步长扫描，默认 3°，可用 1°–5°。返回的是按顺序搜索到的可行组合，无法保证全局最优。

- **承重**。用下游打印件实心质量、重心和转轴计算重力矩，未计入五金和实际填充。活动结构的预筛分数为 `85 / (1 + (T/5) × (3/d)³)`。T 为最不利方向力矩（N·mm），d 为球杆或转轴杆外径（mm），铰链用 3 mm 参考值。5 N·mm 和 3 mm 仅供归一化。开槽、层纹、材料疲劳和卡扣形变均未建模。固定结构此项为 100。活动件的实测证据用于最终门槛，不会在预筛时加分。
- **打印**。对比当前两件的候选打印方向、首层贴床面积、重心投影与悬垂面积。仍须在切片软件检查支撑和热床边界。
- **接缝**。综合局部边缘遮挡率和切分前后净体积差除以截面面积。包含内部空腔，属于外观近似指标。
- **装配和配合**。按装配步骤、五金需求、最小壁厚、开槽及间隙相对喷嘴的尺寸比较。设定壁厚低于两倍喷嘴直径、活动槽窄于喷嘴时拒绝。评分不能代替实物试装、耐久性或平衡验证。

## 比较其他打印方向

完整导出后，可以针对 0.10 mm 截面重心投影在外、无法判断或平面贴床不足 1 mm² 的零件，另生成一版计划。输入目录保持原样。

```bash
uv run python scripts/orientation_variants.py --kit kit --plan-out variant.json -o orientation.json
uv run python scripts/split_for_print.py figure.stl --plan variant.json --out-dir rotated
```

程序叠加原有旋转，尝试以面积较大的凸包面或接近原方向的面支撑。候选在 0.06、0.10、0.15、0.20 mm 四个截面均须有正裕量，第一处至少 1 mm，第二处截面积至少 5 mm²。优先小于等于 26° 的改向，再比较陡悬垂面积占比与截面积。这些阈值用于对照实验。截面改善仍可能伴随悬垂增加、平面贴床不足和清理困难，应对比两版 `physical_review.md` 与实际切片。检查 `orientation.json` 的 `changed`、`unresolved` 和 `invalidated_joints`。需重新测量受影响的活动件，旧格式读数移至诊断文件，绑定读数经回放复核。

# V4.1 本机工作流

从当前源码目录运行 `./ctp doctor`。安装副本首次运行可用 `uv sync --frozen --python 3.11`，视频依赖 `npm ci --omit=dev`、Chrome、Node、FFmpeg 和 ffprobe。脚本会打印实际根目录、提交、候选功能及版本。Git 归档解包后使用代码摘要定位版本。计划文件仍用 schema 4，加载已有计划时重验源文件、方向和工艺。

## 目标与输入

| 目标 | 传给 --goals 的名称 | 附加任务 |
|---|---|---|
| 外观摆件 | appearance | 带座母版与无底座整件 U 对照 |
| 固定装配 | fixed | 固定分件 F 和装配说明 |
| 可动装配 | motion | U 对照、可动分件、试片、原姿及组合姿势筛查 |
| 展示视频 | video | 关键帧、横竖屏成片与逐帧解码 |

所有任务共用一次母版。没有要求的任务不必勾选。任务根目录必须是新路径。现成 GLB、STL 等文件从三维阶段进入。纸图或四视图先用 `ctp views` 进行本地准备与检查，视图歧义留待人工复核。外部重建与真实打印单独安排。输入规格中的 input_mode 保留项目起源，task.json 的 route 记录本次入口。

```sh
CTP="$PWD/ctp"
"$CTP" doctor
"$CTP" run model.glb --goals appearance --out-dir study
STUDIO="/Applications/BambuStudio.app/Contents/MacOS/BambuStudio"
"$CTP" run model.glb --spec print_spec.json --goals appearance fixed motion video \
  --studio "$STUDIO" --out-dir experiment
"$CTP" verify experiment
"$CTP" zip experiment experiment.zip
```

未传 --studio 时切片状态保留 pending。传入后每盘调用本机 Bambu Studio，失败不会发布整包。只操作临时目录和本地文件，不向打印机下发任务。可选 --preferences、--pose、--step-deg 1 和 --stance biped、stand 或 handheld。默认按独立双脚站立检查。--stance 是任务预期，支架工况需要实物另验。所有角度为局部轴角度。

## 方案选择

默认可动对照为 A 自适应、D 跳过膝部切面、E 取 A 的替代打印朝向。D 与 A 使用相同硬约束。E 先探索凸包朝向，再用实际截面、热床、回放和局部试样复核。没有替代方向或某一方案无解时保留原因。所有可动方案都失败则不交付。U 只作无切割参照。要求运动时 U 不参与替代。相同动作、五金、站立和力矩状态下，比较件数、切面、打印盘数、几何附着风险、耗料、时间和支撑量。保留原结果便于复核，comparison.json 的 dominated_by 给出各项都不差且至少一项更好的候选。候选范围受姿势、切面与搜索预算限制。

指定 --recipe 后按 JSON 中的顺序生成。每项可单独声明 preferences、pose 和 regions。改向项单独使用 orient_from 引用已产生的候选。全局 --pose 不能被局部姿势改写。各项可设不同的动作需求用于比较，共享相同的材料、密度、硬件规格和打印工艺。赛罗原始 GLB 可使用 [五组设计](../templates/comparison_example.json)，其中 C 固定腰部，B 与 D 免五金，E 只改变 A 的打印摆放。具体部位名称需要与模型结构相符。

```sh
"$CTP" run ultraman_zero_v5_raw.glb --spec print_spec.json --name ultraman_zero \
  --recipe templates/comparison_example.json --goals appearance fixed motion video \
  --step-deg 1 --studio "$STUDIO" --out-dir Zero-Repeat
```

## 切片、试样与封包

- 生效规格和传递给选型器的材料设置分别在 master/effective_spec.json 与 master/preferences.json。工艺模板匹配 A1、喷嘴和 PLA。0.4 / 0.2 mm 使用不同层高、冷却和 Z 抬升。未提供适配器的材料或机器保留几何实验，避免套用 A1 预设。
- 独立切片可用 `ctp slice --studio "$STUDIO" --template 工艺.json --density 1.24 --out-dir 检查目录 盘.3mf`。可传 --bbl 指定 BBL 目录。--threshold 35 用于受控对照，另存到实验目录。检查有效预设、盘内对象数、首层挤出、范围、归档 CRC 与刀路摘要。逐盘报告保留警告、预测总克数与时间、支撑估算和首层路径图。支撑质量依据 Support 系列正向相对挤出长度乘线材截面积与密度估算，未代替实际称重。首层图为 XY 投影，圆弧简化成弦。
- 每一盘先查看首层和孔口支撑，再按通用试片、同向局部件、正式件的顺序规划试印。同向短样保留开孔方向，截短后工件高度、力臂和散热仍会改变。保持力矩见 [关节验收](holding_v41.md)。更改几何、材料批次、后处理、喷嘴或摆放会影响证据。
- 正式包只提供几何 3MF。导入时检查打印机、喷嘴、耗材、层高、打印板、支撑和排布。机器 G-code 留在切片临时目录。原片、切片、测量和装配质量分别验收。切片通过无法覆盖清理时间、插拔寿命、附着、冷却、立姿或持姿。
- 分步骤执行时可对含 task.json、master 和 kits 的未封包目录运行 `ctp slice-all ROOT --studio "$STUDIO"`、`ctp render ROOT`、`ctp compare ROOT` 和 `ctp seal ROOT --require-slices`。保留已切且参数匹配的结果。更换文件或规格后使用新目录重建受影响的任务。封包后 `ctp verify ROOT` 核对 SHA256、相对路径及文件集合。清单用于发现变更，不提供数字签名。
- 实测空表位于 cleanup.csv。用 `ctp cleanup ROOT --init --csv ../measurements.csv` 在包外建立副本。填完用 `ctp cleanup ROOT --csv ../measurements.csv -o ../result.json` 汇总。缺测字段保留待验证。

## 回归

```sh
.venv/bin/python -B -m unittest discover -s tests
node --test tests/test_showcase41.mjs
```

安装入口和原仓库分离。V4.1 不自动迁移或修改旧项目，旧版与新版输出应分别保存。

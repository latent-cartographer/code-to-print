> 本页记录 4.2 和显式旧盘复核步骤。4.3 新模型的默认流程见 [自动重切](workflow43.md)。

# Code-to-Print 4.2 ｜ 可动分件的复核与交付

原有母版、固定装配、可动选型、通用试配、真实切片和双画幅展示继续使用 [基础流程](workflow41.md)。本版新增局部外形对照、旧动作逐样本复测、旧件复用检查、持姿实测和基于真实分层路径的打印预演。

## 运行条件

在独立源码目录完成安装。命令通过脚本实际路径查找本地环境，不依赖调用目录。Python 3.11 与 uv 用于几何计算。Node、Chrome、FFmpeg 和 FFprobe 用于双画幅视频。局部复核需要 C++17 编译器。A1 打印镜头还需要 macOS、Metal 设备与命令行开发工具。实际切片使用本机安装的 Bambu Studio 和其中的 BBL 预设。所有控制台运行只写本地文件，不连接打印机。

```sh
uv sync --frozen --python 3.11
npm ci
./ctp doctor
.venv/bin/python -B -m unittest discover -s tests -v
node --test tests/*.mjs
```

## 已有模型、已有项目的完整回归

用环境变量提供原始文件，输出目录和 ZIP 名均需全新。下列两个示例 JSON 专供本次 180 mm 赛罗案例。切换角色请新建配置文件。已有 GLB 直接生成母版，历史四视图只做独立核对，避免再次上传或生成角色。

```sh
STUDIO=/Applications/BambuStudio.app/Contents/MacOS/BambuStudio
./ctp run "$GLB" --spec "$SPEC" --name ultraman_zero \
  --view-sheet "$SHEET" --recipe templates/comparison_example.json \
  --revision templates/revision_example.json --prior-project "$OLD_NINE" \
  --prior-reprint "$OLD_PATCH" --goals appearance fixed motion video \
  --step-deg 1 --studio "$STUDIO" --out-dir "$KIT" --keep-work
./ctp verify --deep "$KIT"
./ctp zip "$KIT" "$ARCHIVE"
```

- 可选的 --view-sheet 重切四视图并做解剖特写。--keep-work 出错时保留同名 .partial 供排查。验收通过后目录才改为目标名。机器路径始终在独立临时目录中处理。
- 常规 motion 工作流在编译器可用时检查所有含球关节的入围套件。请看 visible-screen.json 中的 review 项。条件不足记未执行。需要详细复核、补打或 A1 分层预演时显式传 --revision。
- --revision 要求 motion 和一个成功导出的参考方案。当前支持球关节、直插防脱转轴、固定件与销。含金属铰链的套件仍走基础流程，不能把五金包络从几何验收中省略。
- 省略 --studio 只做几何与动作复核。原生混层项目适配 A1、0.4 mm 喷嘴、PLA、256 mm 热床、首层 0.20 mm。保留单件工艺并重新打开切片。只有同时启用 --studio、--revision 和 video 才生成打印实景模拟。基础 video 保留未分件母模展示。
- 缺少可核对的旧盘时，不提供补打承诺。首次项目不要沿用示例的 prior_project_sha256。--prior-project 只读原生单盘工程，检查对象清单、方向、缩放、顶点和面心到表面的距离、体积和工艺。--prior-reprint 进一步核验已有的补打盘，允许平面位置变化。仅在对象、几何和工艺匹配时提示复用，保留单独的实测身份。
- 完整入口见 index.html。revision/README.md 含选盘、同向试件、层高、装配、实测和影片说明。kits 与 master 内的项目用于对照。不要混用各方案的打印件、持姿表与影片。

## 改用其他模型

复制 [分件配置](../templates/revision_example.json)，将输入摘要更新为实际原始模型的 SHA-256，设计编号和关节名改为参考套件 plan.json 中的值。不适用的 previous_trial、swivels、land_gap_mm、layer_overrides、camera_center_xy_mm 和旧盘摘要请删去。previous_trial 仅新增一项候选，仍需通过所有检查。配置参数以毫米与角度表示。没有指定镜头中心时按模型边界估算，使用新比例或构图时检查抽帧。

| 参数 | 作用 |
|---|---|
| ball_joints / region_mm | 为每个球关节指定原位复核半径，原球心固定为新旧视窗中心 |
| land_gap_mm / swivels | 选填的球窝内接触带和直插轴头。尺寸由本机实物试验决定 |
| external_gap_mm | 外壳球面分界间隔，独立于球头径向配合 |
| max_shift_mm / previous_trial | 限制轴心位移。已有试验的 shift_mm 在局部正交坐标系中表示 |
| views_deg / pitch_mm / depth_mm | 含正面的偏航角、采样间距、后退和前凸阈值 |
| max_loss_pct / max_add_pct | 选用候选可接受的局部后退比例、前凸与新增轮廓比例 |
| tilt_deg / bearing_step_deg / twist_step_deg | 逐球倾角、倾转方向间隔、自转间隔 |
| random_poses / seed | 固定种子的组合采样，在记录的逐关节网格之外补查同时运动 |
| pose_test | 实测延时、磨合次数、长测时长、漂移限值。是本轮方案参数，需按使用场景设定 |
| layer_overrides | 按正式对象名设置层高，同向试件跟随来源部件 |

## 失效时如何判读

1. 保留未切母模。原平切、同心球面、依据原轮廓凹处选切口、轴心内移及可选已有试验均从母模重建。禁止未经要求加遮缝外饰。局部像素只取第一可见点。以原位母模的可见视线为分母，统计后退或透空、前凸和新增轮廓。查看 seams.png、candidates.json 和双间距 resolution-check.json。内部空腔体积不能代替这些比例。对极端视角、活动后外观及真实支撑痕仍需复核。
2. 优先按装配和动作筛选。保留旧版通过集合，按局部轴、旋转顺序与层级复测每一个已通过姿态。任何丢失均记录样本号、角度和交叠部位并淘汰。加测目标动作插值和末端轨迹。三角形包围盒树用于初筛，命中后做实体布尔运算，另对未命中样本抽检。离散采样和球面接触带近似不能证明连续无干涉、材料弹性或寿命。
3. 复用同时检查 STL 摘要、模型到打印坐标变换、交界尺寸、轴心和带下游件的插装路径。球口与开槽轴按允许变形区域建模，禁止把接触豁免当成实物装得进的证明。轴心改变后重新计算下游实心重量、力臂、力矩和测量身份。
4. 原生工程重新切片，按对象回读实际挤出 Z 间隔、占床、标签和支撑邻近点。支撑邻近提示需要逐层查看，无法自动保证拆得干净。清理前后、打磨和加衬垫分样本记录。
5. 影片与装配共用 revision/identity.json。输出盘、分层路径、动画帧表、STL、球心或变换不一致即停。喷头镜头仅允许同一局部随挤出增长，全盘延时时隐藏喷头与横梁，离开打印区后模型不再生长。成品段共用整套装配与整盘纹理，补打影片的打印段只读补打盘。对最终 MP4 逐帧查时间戳、切点、图像序列、音量、静音与音画长度。真实层序经过压缩，机械运动与声音是模拟。人工检查抽帧后再对外展示。
6. 封包后用 verify 检查路径和摘要，用 verify --deep 重建旧版、重跑新旧可见表面、运动和插装复算，并重新解码成片。校验清单不构成签名。任何手工改件、重切片或换材料均应保存新版本。

## 持姿实测

复用基础版的 [力矩说明](holding_v41.md)。从 revision 中选择实际盘对应的 posture-full.csv、posture-reprint.csv 或已匹配旧盘的 posture-previous.csv。也可在包外生成包含所有方案的表。勿改前四列，留空代表未测，数值 0 代表测得为零。

```sh
./ctp posture "$KIT" --init --out blank.csv
./ctp posture "$KIT" --csv filled.csv --out observations.json
```

- 使用 ISO 8601 带时区时间、唯一试件编号和实际耗材批号。原样使用 none 或仅清支撑。打磨、加胶、垫片另记，不能将改件表现归给原件。
- 扣入、转动、是否无外物承托分别填是或否。固定躯干，先装手再测肩。统一角度参考，注明姿势、机位和无法抬平等情况。
- 记录手扶角、松手角、延时秒数和延时角。往复后再填四项，并记录长测时长和角度。起滑力矩单独填写 N·mm。扣住但立即下落应显示扣入通过、松手失败。未测长期漂移保留待测。
- 结果中缺测、样本不匹配与实测失败分开。判定只适用于所记录的实例。它不会把整包升级成量产合格。

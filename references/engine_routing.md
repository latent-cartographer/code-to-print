# 引擎路由手册 · 2D 生图与 3D 高模生成

本 Skill 默认优先走 **零额外 API 费用、精度最高** 的外部 Chrome MCP 联动路线，同时预留标准 API 路线作为备选。

---

## 一、2D 灰模 / 四视图生成路由

### 默认路线（推荐）：外部 Chrome MCP → ChatGPT（已登录账号）
1. 通过 `chrome-devtools` MCP 调用 `list_pages` 确认外部 Chrome 连接正常；
2. 打开或复用 `https://chatgpt.com/` 标签页；
3. 使用 `upload_file` 上传清洗后的 `inputs/sketch_clean_1024.png`（注意：`chrome-devtools` MCP 仅允许访问当前工作区目录内的文件）；
4. 填入 [prompts_library.md](./prompts_library.md) 中的灰模主视图提示词发送，使用 `schedule` 定时等待约 50–60 秒；
5. 通过 `evaluate_script` 读取生成的 `<img>` 原始 `blob:` 字节流并解码保存为无损 PNG（`turnaround/00_clay_hero.png`），**严禁截图降分辨率**；
6. 在同一 ChatGPT 对话里继续请求生成 16:9 横向正交四视图并保存为 `turnaround/00_4view_sheet.png`。

### 备选路线
- **内置 `image-generator` Subagent**：配额充足时可直接一步调用（遇 `HTTP 429` 自动切回外部 Chrome MCP → ChatGPT）。
- **用户自带图**：若用户已在即梦 / Midjourney / 手绘完成灰模或四视图，直接接入 Stage 2。

---

## 二、3D 高模重建路由

### 默认路线（推荐）：外部 Chrome MCP → 腾讯混元 3D V3.6 (`https://3d.hunyuan.tencent.com/studio/creation/model/high`)
1. 在外部 Chrome 打开或复用 `3d.hunyuan.tencent.com/studio/creation/model/high`（通常每日含免费高模额度）；
2. 确认参数设置：
   - 模式：**高模生成 → 图生 3D → 上传多视图**（若仅单图则用「上传单图」）
   - 模型版本：**`3D生成 - V3.6`**（或最新高模版本）
   - 模型面数：**`500k`**（180–220mm FDM 打印的黄金面数：平均边长 ~0.18mm，远细于 0.4mm 喷嘴，同时切片与渲染流畅；仅当做超大尺寸或极端雕刻细节时选 `1M`）
   - 纹理生成：
     - **单色打印 + 丙烯笔手涂** → **关闭「纹理生成」**（出纯白模几何，更快且刻线最干净）；
     - **彩色 360° 涂装参考 / 彩色效果视频 / AMS 多色** → **开启「纹理生成」**（PBR 材质）。
3. **【生死攸关 · 左右视图槽位防反规则】**：
   点开「添加多视图」弹窗后，必须以**弹窗中央小鲸鱼参考图标的朝向**为准，严禁盲按文件名上传：
   - **`上传正图`**：角色正面朝向镜头
   - **`上传背图`**：角色背面朝向镜头
   - **`上传左图`**：小鲸鱼**头部朝画面左侧 `←`** → 上传**角色面朝画面左侧 `←`** 的那张侧视图
   - **`上传右图`**：小鲸鱼**头部朝画面右侧 `→`** → 上传**角色面朝画面右侧 `→`** 的那张侧视图
4. 点击「立即生成」，使用 `schedule` 按页面预计剩余时间（通常 2–3 分钟）定时唤醒，完成后点击「下载 → `glb`」，从 `~/Downloads/` 拷贝至 `raw_3d/`。

### 备选路线（API / 开源云端 / 本地离线）
- **微软 TRELLIS / TRELLIS.2（MIT 开源）**：适合需要纯 MIT 商用协议的场景，可在 Hugging Face Space / Replicate / Fal 调用多视图或单图生 `.glb`。
- **商业 API（Tripo / Meshy / Rodin / 混元 3D API）**：如需全无人值守批处理，可接入对应 REST API 将 4 张 PNG 提交并拉回 `.glb`。
- **Apple Silicon 本地离线（M4 16GB）**：若需完全断网，可选轻量 Shape-only 模型（TripoSG / MLX 量化版 Hunyuan3D Shape-only），精度略低于云端 V3.6 满血多视图。

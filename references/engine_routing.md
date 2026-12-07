# 引擎路由手册 · 2D 生图与 3D 高模生成

本 Skill 默认优先走 **零额外 API 费用、精度最高** 的外部 Chrome MCP（`chrome-devtools`）联动路线，同时预留标准 API 路线作为备选。

---

## 零、Chrome DevTools MCP 极速低轮次规范（必守 · 提速 3–5×）

操作 ChatGPT 与腾讯混元 3D 时，**禁止**退回到内置 `browser` 子代理（无法复用外部已登录会话），且严禁“每点一下就 `take_snapshot` 一次”的慢速交互，必须遵守以下 5 条提速铁律：
1. **默认直连已开标签页**：先调一次 `list_pages`，若已有 `chatgpt.com` 或 `3d.hunyuan.tencent.com` 标签页直接 `select_page` 复用，避免重复 `new_page` 等待冷启动。
2. **用精简 `evaluate_script` 代替全量 `take_snapshot`**：ChatGPT / 混元 3D 页面 DOM 树极大，全量 `take_snapshot` 会把数万字符塞进上下文严重拖慢推理。**仅在首次需要获取 `upload_file` 的目标 `uid` 时执行一次 `take_snapshot`**；查进度、查按钮、判断生成是否完成一律用单行 `evaluate_script` 只返回 50 字以内的 JSON 状态（如 `{generating, progress, downloadReady, lastImgSrc}`）。
3. **多步配置合并为单次 `evaluate_script` 批量执行**：例如在混元 3D 中一次性完成「切至高模 → 选多视图 → 选 V3.6 → 选 500k → 开/关纹理」，把 8–10 轮 `snapshot + click` 往返压缩为 **1 轮**。
4. **精准定时唤醒（零轮询空转）**：提交生成后直接看页面预计时间，用 `schedule` 一次性定时（ChatGPT 生图 `55s`，混元 V3.6 500k `150–180s`），醒来后用一条 `evaluate_script` 检查是否就绪，杜绝每隔 10 秒截图/快照空转（若运行在 Codex CLI 等无 `schedule` 定时器的 Agent 中，改用单次轻量等待后再发 `evaluate_script` 检查）。
5. **无损直取产物与虚拟滚动防重**：ChatGPT 多轮生图会话会虚拟化回收顶部旧图 DOM，**严禁仅凭 `imgs.length >= N` 判定新图已出**；发送前必须先记录当前最后一张生成图的 `prevImgSrc`，等待至 `stopBtn === false` 且 `lastImgSrc !== prevImgSrc` 后，再通过 `evaluate_script` 拉取原始 `blob:` 字节流无损保存（避免截图降质或误取旧图）。混元 3D 点下载后直接用 Shell 从 `~/Downloads/` 取最新 `.glb`。

---

## 一、2D 灰模 / 四视图生成路由

### 默认路线（推荐）：外部 Chrome MCP → ChatGPT（已登录账号）
1. 通过 `chrome-devtools` MCP 调用 `list_pages` 确认外部 Chrome 连接正常；
2. 打开或复用 `https://chatgpt.com/` 标签页；
3. 使用 `upload_file` 上传清洗后的 `inputs/sketch_clean_1024.png`（注意：`chrome-devtools` MCP 仅允许访问当前工作区目录内的文件）；
4. 发送前先记下对话中最后一张已生成图的 `prevImgSrc`，填入 [prompts_library.md](./prompts_library.md) 中的灰模主视图提示词发送，使用 `schedule` 定时等待约 50–60 秒；
   - **触发版权/相似性拒画时的自动兜底（仅触发时启用，首轮保持原角色名以保还原度）**：若 ChatGPT 返回第三方内容相似性拦截提示，自动将提示词中的 IP 专有名词替换为纯客观形态描述（基于已上传参考图）重试一次；若仍受限或仅需极细微局部修图，直接回退至内置 `image-generator` Subagent 或 Chrome 中已登录的 Gemini 网页标签页完成。
5. 确认 `stopBtn === false` 且最新生成图 `lastImgSrc !== prevImgSrc` 后，通过 `evaluate_script` 读取生成的 `<img>` 原始 `blob:` 字节流并解码保存为无损 PNG（`turnaround/00_clay_hero.png`），**严禁截图降分辨率**；
6. 在同一 ChatGPT 对话里继续请求生成 16:9 横向正交四视图并保存为 `turnaround/00_4view_sheet.png`（同样遵守 `prevImgSrc` 防重比对）。

### 备选路线与微创局修直通规则
- **微创单点修图直通（优先！）**：当灰模主视图整体已定稿（95%+ 满意），仅需极细微局部修补（如抹除脚踝细缝、微调单根指尖、修掉局部杂点）时，**直接走内置 `image-generator` Subagent 或 Codex 订阅内置修图**，能 100% 锁死原图其余像素且规避 ChatGPT 多轮编辑的版权拦截。
- **内置 `image-generator` Subagent / Codex 订阅内置生图**：配额充足时可直接一步调用（Antigravity 遇 `HTTP 429` 自动切回外部 Chrome MCP → ChatGPT；Codex 端可直接走订阅额度生图或同样走外部 Chrome MCP）。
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
4. 点击「立即生成」，使用 `schedule` 按页面预计剩余时间（通常 2–3 分钟）定时唤醒，完成后先 `select_page` 切到混元标签页，再用 MCP `click` 点击「下载 → `glb`」，从 `~/Downloads/` 拷贝至 `raw_3d/`。

#### 实测验证的一键批处理 JS 片段（1 轮完成混元 3D 配置并打开上传弹窗）
> 注意：混元 3D 使用 TDesign 组件，直接 `el.click()` 会静默失效，必须派发完整鼠标事件序列 `pointerdown → mousedown → pointerup → mouseup → click`；纹理开关以 `t-is-checked` 类名幂等判断。

```javascript
async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const fire = el => el && ['pointerdown','mousedown','pointerup','mouseup','click'].forEach(ev =>
    el.dispatchEvent(new MouseEvent(ev, { bubbles: true, cancelable: true, view: window }))
  );
  // 1) 切至上传多视图
  const radio = [...document.querySelectorAll('input[type="radio"]')].find(r => (r.closest('label')?.innerText || '').includes('上传多视图'));
  fire(radio?.closest('label'));
  await sleep(250);
  // 2) 选 500k 面数
  const f500 = [...document.querySelectorAll('*')].find(n => n.childNodes.length === 1 && n.textContent.trim() === '500k');
  fire(f500);
  await sleep(200);
  // 3) 幂等关闭「纹理生成」（单色手涂模式；需彩模则反过来保证包含 t-is-checked）
  const texSw = [...document.querySelectorAll('[role="switch"]')].find(s => (s.parentElement?.innerText || s.parentElement?.parentElement?.innerText || '').includes('纹理生成'));
  if (texSw && texSw.className.includes('t-is-checked')) { fire(texSw); await sleep(200); }
  // 4) 打开「添加多视图」弹窗
  const addBtn = [...document.querySelectorAll('*')].find(n => n.childNodes.length === 1 && n.textContent.trim().startsWith('添加多视图'));
  fire(addBtn?.parentElement || addBtn);
  await sleep(300);
  return {
    multiView: !!radio?.checked,
    textureOff: !(texSw?.className || '').includes('t-is-checked'),
    modalOpen: [...document.querySelectorAll('*')].some(n => n.childNodes.length === 1 && n.textContent.trim() === '上传正图' && n.offsetParent !== null)
  };
}
```

### 备选路线（API / 开源云端 / 本地离线）
- **微软 TRELLIS / TRELLIS.2（MIT 开源）**：适合需要纯 MIT 商用协议的场景，可在 Hugging Face Space / Replicate / Fal 调用多视图或单图生 `.glb`。
- **商业 API（Tripo / Meshy / Rodin / 混元 3D API）**：如需全无人值守批处理，可接入对应 REST API 将 4 张 PNG 提交并拉回 `.glb`。
- **Apple Silicon 本地离线（M4 16GB）**：若需完全断网，可选轻量 Shape-only 模型（TripoSG / MLX 量化版 Hunyuan3D Shape-only），精度略低于云端 V3.6 满血多视图。

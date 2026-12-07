# 提示词库 · 从任意 2D/文字输入到 3D 打印专用灰模与四视图

> **核心原则**：只要用户打算**单色 PLA 打印 + 丙烯马克笔手涂**，就必须把彩色图案全部转为**纯浅灰哑光雕塑白模（GK 灰模）**，把每一条分色边界雕成 **`0.6–0.8 mm` 清晰物理凹槽与凸起装甲层**；同时必须强制写入**手部解剖约束**，杜绝“五根手指一样长 / 缺少对生大拇指”的 AI 常见翻车。

---

## 1. 手绘草图 / 2D 概念图 / 彩图 → 3D 雕塑灰模主视图

> 输入：`inputs/sketch_clean_1024.png` 或用户提供的 2D 原画/参考图

```text
Transform this reference image of [CHARACTER / SUBJECT] into a hyper-detailed, unpainted matte light-grey ZBrush 3D clay sculpture (Japanese resin garage kit / GK prototype) engineered specifically for FDM 3D printing and hand-painting with acrylic markers.

CRITICAL REQUIREMENTS:
1. FAITHFUL POSE & SILHOUETTE: Preserve the exact stance, proportions, silhouette, and key costume/armor motifs from the reference. Keep both feet planted firmly flat on the same horizontal ground plane (no pedestal yet).
2. STRICT ANATOMICAL HANDS & PROPORTIONS (ZERO MUTATIONS):
   - Each hand MUST have strictly 5 anatomically accurate digits: 4 long articulated fingers/claws PLUS 1 distinctly SHORTER, thicker, lower-set opposable thumb angled naturally inward on the inner palm side.
   - NEVER render 5 equal-length parallel fingers or fused webbed fingers. Verify BOTH left and right hands carefully.
3. PURE UNPAINTED MATTE LIGHT-GREY CLAY (ZERO COLOR):
   - Render strictly in uniform smooth matte light-grey ZBrush clay / grey resin primer (NO red, NO black, NO yellow, NO painted colors).
   - Convert EVERY color boundary, stripe, armor panel, emblem, and seam from the reference into physically sculpted raised plates with crisp, deeply recessed 0.6–0.8mm panel-line grooves so acrylic markers can follow physical grooves cleanly.
4. FDM-PRINTABLE SOLIDITY (0.4mm NOZZLE READY):
   - Give protruding tips (claws, fins, horns, thin blades, antennae) sturdy beveled solid thickness (tapering to at least ~1.2–1.5mm at the tip, NEVER razor-thin fragile needles).
   - Keep overhangs clean and avoid floating/disconnected micro-ornaments.
5. LIVE-ACTION / COSPLAY PHOTO DE-FABRICATION (APPLY IF INPUT IS A REAL PHOTO / TOKUSATSU SUIT):
   - Eliminate human-actor rubber/fabric suit artifacts: remove cloth wrinkles, bulky overhanging trouser cuffs, separate rubber boot collars, and thick glove-cuff gaps.
   - Sculpt authentic official Japanese GK / Bandai statue proportions with seamless calf-to-boot transitions (zero ankle cut-line or loose cuff) while preserving the character's canonical minimalist boot silhouette (smooth upper + thin crisp low-profile flat outsole and subtle heel contour — NEVER invent modern sneaker paneling or unfaithful armor ridges on smooth classic boots).
6. CLEAN STUDIO RENDER FOR 3D RECONSTRUCTION:
   - Full body centered from highest crest/fin to foot soles with generous breathing margin on all sides.
   - Pure solid flat white background (#FFFFFF), soft neutral clay studio lighting with crisp ambient occlusion, NO floor cast shadow, NO text, NO watermark.
```

---

## 2. 灰模主视图 → 正交四视图拼图（供混元 3D 多视图输入）

> 输入：已通过手部/面部检查的 `turnaround/00_clay_hero.png`

```text
Create a clean 4-view orthographic character turnaround sheet (Front view, Right side view, Back view, Left side view arranged side by side in a single horizontal 16:9 row, evenly spaced with generous pure-white gaps between views) of this EXACT unpainted matte light-grey ZBrush 3D clay sculpture.

CRITICAL CONSISTENCY RULES:
1. 100% IDENTICAL SCULPT, POSE & HAND ANATOMY across all 4 views:
   - Maintain identical stance, head angle, limb depths, and raised/recessed panel-line grooves.
   - Verify BOTH hands in every visible view show 4 long fingers + 1 clearly shorter, lower-set opposable thumb (never 5 equal-length parallel fingers).
2. COHESIVE BACK VIEW DESIGN:
   - On the back view, sculpt matching biomechanical/armor back plates, shoulder blades, spine ridges, and seam lines in the exact same ZBrush clay relief style.
3. IDENTICAL ORTHOGRAPHIC SCALE & GROUND ALIGNMENT:
   - All 4 figures MUST share the exact same vertical height, with foot soles resting on the exact same horizontal baseline.
4. CLEAN STUDIO OUTPUT:
   - Uniform matte light-grey clay material, pure solid flat white background (#FFFFFF), soft neutral studio lighting, NO floor shadows, NO labels, NO text, NO borders or dividing lines.
```

---

## 3. 局部解剖纠错提示词（Gate-1 未通过时用于局部返工）

> 场景：Gate-1 放大检查发现某只手（如右手）大拇指过长/错位、多指或细节糊掉，直接基于上一版灰模微调：

```text
Keep everything in this matte light-grey ZBrush 3D clay sculpture 100% identical (pose, face, torso, armor panel lines, legs, lighting, white background), EXCEPT strictly fix the [RIGHT / LEFT] hand anatomy:
- Replace the 5 equal-length parallel fingers with anatomically accurate 5-digit hand structure: 4 curved clawed fingers emerging from the knuckles PLUS 1 clearly shorter, thicker, lower-set opposable thumb positioned on the inner palm side angled inward.
- Keep sturdy 3D-printable beveled thickness on every claw tip. Do not alter any other part of the sculpture.
```

---

## 4. 纯文字描述起稿提示词（无参考图时）

> 先用此模板直接产出 `00_clay_hero.png`，经用户确认造型后再进第 2 节四视图：

```text
Design an original collectible figurine of [USER DESCRIPTION] as a hyper-detailed, unpainted matte light-grey ZBrush 3D clay sculpture (Japanese resin garage kit prototype) built for FDM 3D printing on a Bambu Lab A1.
Pose: [DYNAMIC GROUNDED STANCE WITH STABLE WEIGHT DISTRIBUTION].
Hands: strictly 5 anatomical digits per hand (4 fingers + 1 shorter lower-set opposable thumb).
Details: crisp 0.8mm recessed panel-line grooves separating major color zones for easy acrylic marker painting, sturdy beveled tips (>=1.2mm), flat feet on invisible ground plane, pure flat white background (#FFFFFF), no shadows, no pedestal, no text.
```

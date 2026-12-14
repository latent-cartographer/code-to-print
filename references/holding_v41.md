# V4.1 持姿力矩的记录与复核

`holding_gate.json` 给出每个已选活动件的要求和当前证据。先看 `status`，再到 `joints` 对照部位、候选、所需力矩和原因。按最终组合的下游打印件实心质量及重心估算，保持各下游件原始相对姿态，取最不利重力方向。结果未包含填充差异、五金、脚底受力、外载、疲劳或长期下垂。

| 状态 | 含义 |
|---|---|
| `pass` | 匹配样件的读数大于零，且至少达到最终估算值乘 `min_hold_ratio`。此项只评价起滑力矩 |
| `pending` | 未测、工艺信息不全、只有旧格式参考值，或记录因几何与工艺变化失效 |
| `fail` | 匹配的读数或旧格式参考值为零或不足。选型将回退，回放仍可保留几何供排查 |
| `not_applicable` | 没有活动关节 |

只有全部活动关节通过，整套的力矩项才通过。数字模型能导出、切片器能生成路径、力矩一项通过，均无法单独证明实物可用。

## 先确定材料和工艺

以下为偏好文件示例。材料批次须替换成实际标识，未做后处理可填 `none`。使用当前模板时先执行 `shasum -a 256 templates/bambu_a1_figurine_04mm_process.json` 复核摘要。另存或调整工艺时，改用对应工艺文件的 64 位小写 SHA-256。使用母版入口且工艺模板匹配时，可自动补入层高和模板摘要。仍需核对切片器生效值，记录继承设置、覆盖项及后处理变化。

```json
{
  "material": "PLA",
  "density_g_cm3": 1.24,
  "nozzle_mm": 0.4,
  "min_hold_ratio": 1.2,
  "process": {
    "printer": "Bambu Lab A1",
    "layer_height_mm": 0.12,
    "profile_sha256": "8f35cda8fb34df82bac189847206c20143fa784b4ab850767e811782372e630f",
    "material_lot": "替换为实际卷料批次",
    "postprocess": "none"
  }
}
```

默认 `min_hold_ratio` 为 1.2，可按验证要求取 1 至 10。未指定时，`process` 和 `holding_evidence` 均为空对象。先生成方案，再检查 `holding_gate.json` 中的 `missing_metadata`。有缺失时，补齐偏好后重新生成。指纹绑定源 STL、相邻切面及接头尺寸、壁厚、两件各自的打印旋转和接口高度，以及材料、密度、喷嘴和工艺信息。更换生成文件、间隙、方向、材料批次或工艺后，按新模板重新试验。

## 从试印到回放

1. 查看 `local_fit/fit.md`，按正式打印的方向和工艺制作对应部位试件。局部试件适合检查配合。整件的高度、冷却、支撑和实际负载可能不同，仍需用最终件复测。
2. 记录样件编号、处理方法和已完成的活动循环次数。记录起滑力 N 和垂直力臂 mm，两者乘积为 N·mm。球关节取多方向测得的较小值。保留各次原始读数和保持时长，跟踪循环后的变化。
3. 复制当前 `measurement_template.json`，保留已测部位及其候选标识和指纹。填写 `measured_nmm`、`sample_id`、`cycles`。未测条目从提交的记录中删除，勿填零。零代表测量结果为零。空模板只用于填写，无法直接作为实测输入。
4. 将填好的 `holding_evidence` 字段合并到 V4 计划副本或偏好文件中。移除同一候选的旧 `holding_nmm`。用原 STL 执行回放或重新选型，核对新报告中的 `submitted_record`、`fingerprint`、`required_nmm` 与 `reason`。重新选型可能换成其他未测候选，须以最终方案为准。

```bash
uv run python scripts/split_for_print.py figure.stl --plan measured-plan.json --out-dir measured-replay
uv run python scripts/split_for_print.py figure.stl --adaptive --preferences measured-preferences.json --out-dir measured-search
```

模板结构示意如下，实际部位与候选以本次输出为准。

```json
{
  "holding_evidence": {
    "head": {
      "ball-6": {
        "fingerprint": "保留程序生成的指纹",
        "measured_nmm": null,
        "sample_id": "",
        "cycles": null
      }
    }
  }
}
```

指纹检查输入是否匹配，无法验证读数来源、操作者或试印是否真实。工艺、样件及实测记录需可追溯。V3 与缺少工艺信息的 V4 历史计划仍可回放，旧格式读数不会自动成为匹配证据。

# 本机推理和环境

在当前 Skill 根目录运行。项目目录只存代码和依赖。每次测试单独建目录，输入输出不要放在 Skill 内。

```sh
uv sync --python 3.11 --frozen
./ctp doctor
```

- Python 3.11 或 3.12。几何投影、重切与部分运动检查要有 C++17 编译器。检查 `doctor` 报告的实际路径、提交、代码指纹与依赖。`local_mlx` 只检查包可见性，需在可访问 Metal 的进程中执行推理。
- 切片需本机 Bambu Studio。只有需要独立展示视频时才需要 `npm ci --omit=dev`、Node、Chrome、FFmpeg 与 FFprobe。Metal 相机预演另需 macOS 及 Apple 编译器。
- 回归测试可在安装好依赖的根目录执行 `.venv/bin/python -B -m unittest discover -s tests`。原生切片、线上引擎与实际打印需分开记录。

## 仅在本地重建三维

Apple Silicon 选装 MLX 0.31.2。下载公开模型参数只需一次。配置完成后，`ctp local` 不发网络请求。若用户要求源图全程离线，先在本机准备并审核二维视图，避免联网图像生成。

```sh
uv sync --python 3.11 --frozen --extra local
./ctp doctor
```

使用 [腾讯 Hunyuan3D-2mv](https://huggingface.co/tencent/Hunyuan3D-2mv) 的[固定版本参数](https://huggingface.co/tencent/Hunyuan3D-2mv/resolve/3a761b539b29fe4ff64714813aa9560fd66f5de0/hunyuan3d-dit-v2-mv/model.fp16.safetensors)。先核对所用模型的[许可](third_party/Hunyuan3D-2-LICENSE.txt)和[声明](third_party/Notice.txt)。参数文件不随 Skill 分发。

| 文件 | 大小或校验值 |
| --- | --- |
| `model.fp16.safetensors` | 4,928,151,562 字节 |
| SHA-256 | `d36f5881bcdc56726b73e517cd444c13c60732431622da7268145355c8d38e9c` |

从源码根目录进入待测项目。先按 [原图流程](workflow44.md) 使 `intake` 进入 `mesh` 阶段，再执行以下命令。`WORKDIR` 必须是未占用的新路径。

```sh
SKILL_DIR="$(pwd -P)"
cd "$PROJECT_DIR"
WORKDIR="$PWD/local-run"
"$SKILL_DIR/ctp" local intake --checkpoint "$CHECKPOINT" --work "$WORKDIR"
"$SKILL_DIR/ctp" intake intake mesh "$WORKDIR/model.glb" --engine local_mvl
```

`local` 以当前四张图的 SHA-256 绑定原图、模型与输出。记录 `inference.json`、`sample.json`、`latents.npy`、`reconstruction.json` 与 `model.glb`。采样已经完成、解码中断且尚无 GLB 时，重新运行第一条推理命令并追加 `--resume-decode`。若照片、视图、权重、配置或中间表示改变，须另建目录。每次重建后仍要做几何与视觉检查。

[参考架构](https://github.com/Tencent-Hunyuan/Hunyuan3D-2/tree/f8db63096c8282cb27354314d896feba5ba6ff8a/hy3dgen/shapegen) 的多视图编码、扩散和形状解码已改写为本地 MLX 运算。固定种子 0，配置 50 步、引导系数 5、细化网格 384。按层组载入权重，先粗采样再细化表面附近区域，保留原始网格和细小分离体供核对。与其他推理后端数值可能不同。小指缝、细纹和被遮挡的连接处尤其需要查看实测投影。

# Jianying Web Builder

你现在可以通过网页来完成整套流程：

- 上传参考视频
- 上传参考素材库（可选）
- 上传输出素材库（必填，真正要被自动剪辑的素材）
- 按用户 ID 独立输出结果
- 自动分析镜头、画面内容、花字建议、人声文案、自动调色
- 下载“剪映工程文件（JSON 草案）”

## 运行

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

浏览器打开：

- `http://127.0.0.1:8000`

## 网页能力

- 参考视频上传
- 素材库上传（多选）
- 参数配置（采样 FPS / 最短镜头）
- 每个用户单独输出目录：`web_data/outputs/<user_id>/`
- 输出下载：剪映工程 JSON 文件（AI按参考视频节奏自动剪辑输出素材）

## API

### `POST /api/build`

`multipart/form-data` 字段：

- `reference_video`: 参考视频
- `asset_videos`: 参考素材库视频（多文件，可选）
- `output_videos`: 输出素材库视频（多文件，必填）
- `user_id`: 用户标识（可选，默认 `anonymous`）
- `fps_sample`: 镜头采样 FPS（可选）
- `min_shot`: 最短镜头秒数（可选）

返回：

- `download_url`: 工程文件下载地址
- `analysis_preview`: 分析摘要

### `GET /api/download/<user_id>/<filename>`

下载生成的剪映工程 JSON 文件。

## 说明

- 当前输出是“剪映工程草案 JSON + 分析层”，用于自动化拼接与二次编辑。
- 若你提供目标剪映版本导出的真实工程样本，可继续做 1:1 字段精确映射。


## 页面预览能力

- 生成完成后网页会展示实时预览区（前20段）：
  - 镜头节奏与包装建议
  - 自动调色建议参数
  - 人声文案预览（若可转写）


## macOS 一键启动

在项目目录双击 `start_macos.command`，或在终端执行：

```bash
./start_macos.command
```

脚本会自动：
- 创建 `.venv`（首次）
- 安装依赖
- 启动服务 `http://127.0.0.1:8000`

#!/usr/bin/env python3
import json
import uuid
from pathlib import Path
from typing import Dict, Any

from flask import Flask, render_template, request, jsonify, send_file

from auto_jianying import (
    ReferenceAnalyzer,
    ContentAnalyzer,
    SpeechAnalyzer,
    AssetSelector,
    JianyingProjectAdapter,
)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "web_data"
REF_DIR = DATA_DIR / "references"
ASSET_DIR = DATA_DIR / "assets"
OUTPUT_MATERIAL_DIR = DATA_DIR / "output_materials"
OUTPUT_DIR = DATA_DIR / "outputs"

for d in [REF_DIR, ASSET_DIR, OUTPUT_MATERIAL_DIR, OUTPUT_DIR]:
    d.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)


def _safe_filename(name: str) -> str:
    return "".join(ch for ch in name if ch.isalnum() or ch in ("-", "_", ".")) or "file.bin"


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/build", methods=["POST"])
def build_project():
    if "reference_video" not in request.files:
        return jsonify({"error": "缺少参考视频 reference_video"}), 400

    reference = request.files["reference_video"]
    assets = request.files.getlist("asset_videos")
    output_videos = request.files.getlist("output_videos")
    user_id = request.form.get("user_id", "anonymous").strip() or "anonymous"

    if not any(f.filename for f in output_videos):
        return jsonify({"error": "缺少输出素材库 output_videos（请上传要被剪辑的素材）"}), 400

    fps_sample = float(request.form.get("fps_sample", 5.0))
    min_shot = float(request.form.get("min_shot", 1.0))

    task_id = uuid.uuid4().hex[:10]
    user_root = OUTPUT_DIR / _safe_filename(user_id)
    user_root.mkdir(parents=True, exist_ok=True)

    ref_name = f"{task_id}_{_safe_filename(reference.filename or 'reference.mp4')}"
    ref_path = REF_DIR / ref_name
    reference.save(ref_path)

    task_asset_dir = ASSET_DIR / task_id
    task_asset_dir.mkdir(parents=True, exist_ok=True)
    for f in assets:
        if not f.filename:
            continue
        f.save(task_asset_dir / _safe_filename(f.filename))

    # 输出素材库：真正要被自动剪辑的素材
    task_output_material_dir = OUTPUT_MATERIAL_DIR / task_id
    task_output_material_dir.mkdir(parents=True, exist_ok=True)
    for f in output_videos:
        if not f.filename:
            continue
        f.save(task_output_material_dir / _safe_filename(f.filename))

    analyzer = ReferenceAnalyzer(sample_fps=fps_sample, min_shot_sec=min_shot)
    shots = analyzer.detect_shots(ref_path)
    if not shots:
        return jsonify({"error": "未检测到镜头，请检查参考视频"}), 400

    content = ContentAnalyzer()
    shot_analysis = content.analyze(ref_path, shots)

    speech = SpeechAnalyzer()
    voice_segments = speech.detect_voice_segments(ref_path)
    transcript = speech.transcribe_optional(ref_path)
    voice_analysis: Dict[str, Any] = {"voice_segments": voice_segments, "transcript": transcript}

    # 若提供输出素材库，则优先用输出素材库进行自动剪辑；否则回退到普通素材库
    edit_source_dir = task_output_material_dir if any(task_output_material_dir.iterdir()) else task_asset_dir
    selector = AssetSelector(edit_source_dir)
    picks = selector.pick_for_shots(shots)

    project = JianyingProjectAdapter.build_project(picks, ref_path, shot_analysis, voice_analysis)

    out_path = user_root / f"jianying_project_{task_id}.json"
    out_path.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")

    analysis = project.get("analysis", {})
    shot_rows = analysis.get("shot_timing_and_content", [])[:20]
    color_rows = analysis.get("auto_color_grading", [])[:20]

    return jsonify(
        {
            "message": "生成成功",
            "task_id": task_id,
            "user_id": user_id,
            "download_url": f"/api/download/{user_id}/{out_path.name}",
            "analysis_preview": {
                "shots": len(shots),
                "voice_segments": len(voice_segments),
                "flower_text_suggestions": len(project.get("analysis", {}).get("flower_text_suggestions", [])),
                "editing_source": str(edit_source_dir),
                "shot_rows": shot_rows,
                "color_rows": color_rows,
                "transcript_preview": voice_analysis.get("transcript", {}).get("segments", [])[:10],
            },
        }
    )


@app.route("/api/download/<user_id>/<filename>")
def download(user_id: str, filename: str):
    file_path = OUTPUT_DIR / _safe_filename(user_id) / _safe_filename(filename)
    if not file_path.exists():
        return jsonify({"error": "文件不存在"}), 404
    return send_file(file_path, as_attachment=True)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)

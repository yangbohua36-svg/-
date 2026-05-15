#!/usr/bin/env python3
import argparse
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv"}


@dataclass
class Shot:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class ClipPick:
    asset_path: str
    src_start: float
    src_end: float
    timeline_start: float
    timeline_end: float


class ReferenceAnalyzer:
    def __init__(self, sample_fps: float = 5.0, min_shot_sec: float = 1.0):
        self.sample_fps = sample_fps
        self.min_shot_sec = min_shot_sec

    def detect_shots(self, video_path: Path) -> List[Shot]:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise RuntimeError(f"无法打开参考视频: {video_path}")

        src_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        duration = total_frames / src_fps if src_fps > 0 else 0

        step = max(1, int(src_fps / self.sample_fps))
        diffs: List[Tuple[float, float]] = []
        prev_gray = None
        frame_idx = 0

        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if frame_idx % step != 0:
                frame_idx += 1
                continue

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            gray = cv2.resize(gray, (320, 180))
            if prev_gray is not None:
                diff = float(np.mean(cv2.absdiff(gray, prev_gray)))
                t = frame_idx / src_fps
                diffs.append((t, diff))
            prev_gray = gray
            frame_idx += 1

        cap.release()

        if not diffs:
            return [Shot(0.0, duration)] if duration > 0 else []

        diff_values = np.array([d for _, d in diffs], dtype=np.float32)
        threshold = float(diff_values.mean() + diff_values.std() * 1.5)

        cuts = [0.0]
        for t, d in diffs:
            if d >= threshold and (t - cuts[-1]) >= self.min_shot_sec:
                cuts.append(t)

        if duration > 0 and duration - cuts[-1] >= 0.1:
            cuts.append(duration)

        shots: List[Shot] = []
        for i in range(len(cuts) - 1):
            s, e = cuts[i], cuts[i + 1]
            if (e - s) >= self.min_shot_sec * 0.6:
                shots.append(Shot(s, e))

        if not shots and duration > 0:
            shots = [Shot(0.0, duration)]
        return shots


class ContentAnalyzer:
    """分析画面内容和文字包装（轻量版，默认基于OpenCV）。"""

    def __init__(self, sample_per_shot: int = 3):
        self.sample_per_shot = sample_per_shot

    @staticmethod
    def _sample_times(shot: Shot, n: int) -> List[float]:
        if shot.duration <= 0:
            return [shot.start]
        return [shot.start + shot.duration * (i + 1) / (n + 1) for i in range(n)]

    @staticmethod
    def _frame_summary(frame: np.ndarray) -> Dict[str, Any]:
        h, w = frame.shape[:2]
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        brightness = float(np.mean(hsv[:, :, 2]))
        saturation = float(np.mean(hsv[:, :, 1]))
        edges = cv2.Canny(frame, 60, 150)
        edge_density = float(np.mean(edges > 0))

        # 用中心区域估计主体色彩
        ch, cw = h // 2, w // 2
        center = hsv[max(0, ch - h // 6):min(h, ch + h // 6), max(0, cw - w // 6):min(w, cw + w // 6)]
        center_hue = float(np.mean(center[:, :, 0])) if center.size else 0.0

        text_rich_hint = edge_density > 0.08 and brightness > 60
        scene_tag = "动态细节多" if edge_density > 0.12 else "较稳定画面"

        return {
            "brightness": round(brightness, 2),
            "saturation": round(saturation, 2),
            "edge_density": round(edge_density, 4),
            "center_hue": round(center_hue, 2),
            "scene_tag": scene_tag,
            "text_overlay_hint": text_rich_hint,
        }

    def analyze(self, video_path: Path, shots: List[Shot]) -> List[Dict[str, Any]]:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise RuntimeError(f"无法打开参考视频用于内容分析: {video_path}")

        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        details: List[Dict[str, Any]] = []

        for idx, shot in enumerate(shots):
            sample_stats = []
            for ts in self._sample_times(shot, self.sample_per_shot):
                cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000)
                ok, frame = cap.read()
                if not ok:
                    continue
                sample_stats.append(self._frame_summary(frame))

            if sample_stats:
                avg = {
                    "brightness": round(float(np.mean([x["brightness"] for x in sample_stats])), 2),
                    "saturation": round(float(np.mean([x["saturation"] for x in sample_stats])), 2),
                    "edge_density": round(float(np.mean([x["edge_density"] for x in sample_stats])), 4),
                    "text_overlay_hint": any(x["text_overlay_hint"] for x in sample_stats),
                }
            else:
                avg = {"brightness": 0, "saturation": 0, "edge_density": 0, "text_overlay_hint": False}

            details.append(
                {
                    "shot_index": idx,
                    "start": round(shot.start, 3),
                    "end": round(shot.end, 3),
                    "duration": round(shot.duration, 3),
                    "visual_profile": avg,
                    "content_hint": "口播/字幕密集候选" if avg["text_overlay_hint"] else "普通画面",
                    "text_packaging_hint": "建议重点花字" if avg["text_overlay_hint"] else "建议轻包装",
                    "color_grade": ColorAnalyzer.suggest_grade(avg),
                }
            )

        cap.release()
        return details


class ColorAnalyzer:
    """根据画面特征自动给出调色参数建议。"""

    @staticmethod
    def suggest_grade(visual_profile: Dict[str, Any]) -> Dict[str, float]:
        b = float(visual_profile.get("brightness", 0))
        s = float(visual_profile.get("saturation", 0))
        e = float(visual_profile.get("edge_density", 0))

        # 统一映射到温和区间，便于后续映射到剪映具体调色面板
        exposure = max(-20.0, min(20.0, (110.0 - b) * 0.25))
        contrast = max(-15.0, min(25.0, 5.0 + (e - 0.08) * 120.0))
        saturation_adjust = max(-30.0, min(30.0, (95.0 - s) * 0.35))
        highlights = max(-20.0, min(20.0, (130.0 - b) * 0.2))
        shadows = max(-20.0, min(20.0, (105.0 - b) * 0.18))
        temperature = 6.0 if s < 70 else 0.0

        return {
            "exposure": round(exposure, 2),
            "contrast": round(contrast, 2),
            "saturation": round(saturation_adjust, 2),
            "highlights": round(highlights, 2),
            "shadows": round(shadows, 2),
            "temperature": round(temperature, 2),
        }


class SpeechAnalyzer:
    """人声文案分析：优先使用ffmpeg VAD，再尝试whisper转写（可选依赖）。"""

    @staticmethod
    def _run_cmd(cmd: List[str]) -> str:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        return proc.stdout + "\n" + proc.stderr

    def detect_voice_segments(self, video_path: Path) -> List[Dict[str, float]]:
        # 基于静音检测反推有人声区间
        out = self._run_cmd(
            [
                "ffmpeg",
                "-hide_banner",
                "-i",
                str(video_path),
                "-af",
                "silencedetect=noise=-35dB:d=0.3",
                "-f",
                "null",
                "-",
            ]
        )

        silence_start = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", out)]
        silence_end = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", out)]
        pairs = list(zip(silence_start, silence_end))

        # 获取总时长
        duration = 0.0
        cap = cv2.VideoCapture(str(video_path))
        if cap.isOpened():
            fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
            duration = float(frames / fps) if fps > 0 else 0.0
        cap.release()

        if duration <= 0:
            return []

        if not pairs:
            return [{"start": 0.0, "end": round(duration, 3)}]

        voice = []
        cursor = 0.0
        for s_start, s_end in pairs:
            if s_start > cursor:
                voice.append({"start": round(cursor, 3), "end": round(s_start, 3)})
            cursor = max(cursor, s_end)
        if cursor < duration:
            voice.append({"start": round(cursor, 3), "end": round(duration, 3)})
        return [seg for seg in voice if seg["end"] - seg["start"] > 0.2]

    def transcribe_optional(self, video_path: Path) -> Dict[str, Any]:
        try:
            from faster_whisper import WhisperModel  # type: ignore
        except Exception:
            return {
                "available": False,
                "reason": "未安装 faster-whisper，跳过自动转写",
                "segments": [],
            }

        model = WhisperModel("small", device="cpu", compute_type="int8")
        segments, info = model.transcribe(str(video_path), beam_size=5, vad_filter=True)
        result = []
        for s in segments:
            result.append({"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip()})
        return {
            "available": True,
            "language": info.language,
            "segments": result,
        }


class AssetSelector:
    def __init__(self, assets_dir: Path):
        self.assets_dir = assets_dir

    def _video_duration(self, p: Path) -> float:
        cap = cv2.VideoCapture(str(p))
        if not cap.isOpened():
            return 0.0
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        cap.release()
        return float(frames / fps) if fps > 0 else 0.0

    def collect_assets(self) -> List[Tuple[Path, float]]:
        assets = []
        for p in sorted(self.assets_dir.iterdir()):
            if p.suffix.lower() in VIDEO_EXTS and p.is_file():
                dur = self._video_duration(p)
                if dur > 0.2:
                    assets.append((p, dur))
        if not assets:
            raise RuntimeError(f"素材目录中没有可用视频: {self.assets_dir}")
        return assets

    def pick_for_shots(self, shots: List[Shot]) -> List[ClipPick]:
        assets = self.collect_assets()
        timeline_t = 0.0
        picks: List[ClipPick] = []

        for shot in shots:
            need = shot.duration
            best = min(assets, key=lambda x: abs(x[1] - need))
            apath, adur = best
            clip_len = min(need, adur)
            picks.append(
                ClipPick(
                    asset_path=str(apath.resolve()),
                    src_start=0.0,
                    src_end=clip_len,
                    timeline_start=timeline_t,
                    timeline_end=timeline_t + clip_len,
                )
            )
            timeline_t += clip_len
            assets = assets[1:] + assets[:1] if len(assets) > 1 else assets

        return picks


class JianyingProjectAdapter:
    @staticmethod
    def build_project(
        picks: List[ClipPick],
        reference: Path,
        shot_analysis: List[Dict[str, Any]],
        voice_analysis: Dict[str, Any],
    ) -> dict:
        tracks = []
        for idx, p in enumerate(picks):
            shot_meta = shot_analysis[idx] if idx < len(shot_analysis) else {}
            tracks.append(
                {
                    "id": f"clip_{idx}",
                    "type": "video",
                    "asset_path": p.asset_path,
                    "source_range": {"start": p.src_start, "end": p.src_end},
                    "timeline_range": {"start": p.timeline_start, "end": p.timeline_end},
                    "speed": 1.0,
                    "transition": None,
                    "color_adjust": shot_meta.get("color_grade", {}),
                }
            )

        return {
            "meta": {
                "name": f"auto_from_{reference.stem}",
                "reference_video": str(reference.resolve()),
                "generator": "auto_jianying.py",
                "version": 2,
            },
            "tracks": tracks,
            "analysis": {
                "shot_timing_and_content": shot_analysis,
                "voiceover": voice_analysis,
                "flower_text_suggestions": [
                    {
                        "time": x["start"],
                        "suggestion": "此段可叠加关键词花字",
                    }
                    for x in shot_analysis
                    if x["text_packaging_hint"] == "建议重点花字"
                ],
                "auto_color_grading": [
                    {
                        "shot_index": x.get("shot_index"),
                        "time": x.get("start"),
                        "params": x.get("color_grade", {}),
                    }
                    for x in shot_analysis
                ],
            },
        }


def parse_args():
    p = argparse.ArgumentParser(description="自动分析参考视频并输出剪映工程草案")
    p.add_argument("--reference", required=True, type=Path, help="参考视频")
    p.add_argument("--assets", required=True, type=Path, help="素材目录")
    p.add_argument("--output", required=True, type=Path, help="输出工程 JSON")
    p.add_argument("--fps-sample", type=float, default=5.0, help="采样 FPS")
    p.add_argument("--min-shot", type=float, default=1.0, help="最短镜头时长(秒)")
    return p.parse_args()


def main():
    args = parse_args()

    analyzer = ReferenceAnalyzer(sample_fps=args.fps_sample, min_shot_sec=args.min_shot)
    shots = analyzer.detect_shots(args.reference)
    if not shots:
        raise RuntimeError("未检测到镜头，请检查参考视频")

    content = ContentAnalyzer()
    shot_analysis = content.analyze(args.reference, shots)

    speech = SpeechAnalyzer()
    voice_segments = speech.detect_voice_segments(args.reference)
    transcript = speech.transcribe_optional(args.reference)
    voice_analysis = {"voice_segments": voice_segments, "transcript": transcript}

    selector = AssetSelector(args.assets)
    picks = selector.pick_for_shots(shots)

    project = JianyingProjectAdapter.build_project(picks, args.reference, shot_analysis, voice_analysis)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"完成: 检测镜头 {len(shots)} 段, 输出工程文件: {args.output}")


if __name__ == "__main__":
    main()

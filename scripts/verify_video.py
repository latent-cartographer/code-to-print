"""Check exported showcase MP4s against the effective print spec and decode both streams."""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile

SIZES = {"16x9": (1920, 1080), "9x16": (1080, 1920)}
SCHEMA = Path(__file__).resolve().parents[1]/"templates/print_spec.schema.json"


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _expected(spec):
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))["properties"]["showcase_video"]
    options = spec.get("showcase_video", {})
    _require(isinstance(options, dict), "expected a showcase_video object")
    settings = {k: options.get(k, v["default"]) for k, v in schema["properties"].items()}
    aspects, fps, duration = (settings[k] for k in ("aspects", "fps", "duration_sec"))
    _require(isinstance(aspects, list) and aspects and all(a in SIZES for a in aspects)
             and len(set(aspects)) == len(aspects), "invalid or repeated showcase_video.aspects")
    _require(type(fps) is int and fps > 0 and type(duration) in (int, float)
             and math.isfinite(duration) and duration > 0, "invalid showcase_video fps or duration")
    # Match Math.round in render_model_showcase.mjs, including half-frame ties.
    frames = math.floor(fps*duration + .5)
    _require(frames > 0, "showcase_video duration is shorter than half a frame")
    return dict(aspects=aspects, duration_sec=duration, fps=fps, frames=frames,
                dimensions={k: list(SIZES[k]) for k in aspects},
                audio=dict(codec="aac", sample_rate_hz=48000, channels=2))


def _command(args, timeout):
    proc = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          errors="replace", timeout=timeout)
    # ffprobe may report decoder errors even with exit code zero.
    _require(proc.returncode == 0 and not proc.stderr.strip(),
             f"{args[0]} failed ({proc.returncode}) {proc.stderr.strip()[-1000:]}")
    return proc.stdout


def _digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def _inspect(path, target):
    digest = _digest(path)
    timeout = max(60, math.ceil(target["duration_sec"]*8))
    probe = json.loads(_command([
        "ffprobe", "-v", "error", "-of", "json", "-show_format", "-show_streams",
        "-show_frames", "-show_entries", "frame=media_type,best_effort_timestamp,nb_samples",
        str(path),
    ], timeout))
    tracks = {s["codec_type"]: s for s in probe["streams"]}
    _require(len(probe["streams"]) == 2 and set(tracks) == {"audio", "video"},
             "expected exactly one video track and one audio track")
    video, audio = tracks["video"], tracks["audio"]
    _require("mp4" in probe["format"]["format_name"].split(",") and video["codec_name"] == "h264"
             and video["pix_fmt"] == "yuv420p", "expected MP4 with H.264 yuv420p")
    size = [video["width"], video["height"]]
    aspect = next((k for k, dims in target["dimensions"].items() if dims == size), None)
    _require(aspect and video.get("sample_aspect_ratio") in (None, "N/A", "1:1")
             and not any(s.get("rotation", 0) % 360 for s in video.get("side_data_list", [])),
             f"unexpected or rotated video dimensions {size}")
    for label in SIZES:
        _require(f"_showcase_{label}_" not in path.name or aspect == label, "mislabelled aspect")
    fps, frames = target["fps"], target["frames"]
    _require(Fraction(video["avg_frame_rate"]) == Fraction(video["r_frame_rate"]) == fps,
             f"unexpected video frame rate, expected {fps} fps")
    v_frames = [f for f in probe["frames"] if f["media_type"] == "video"]
    _require(len(v_frames) == frames == int(video["nb_frames"]),
             f"decoded {len(v_frames)} video frames, expected {frames}")
    v_tick = Fraction(video["time_base"])
    duration = float(video["duration"])
    _require(abs(duration-frames/fps) <= 1e-5, f"unexpected video duration {duration}")
    for i, frame in enumerate(v_frames):
        _require(abs(frame["best_effort_timestamp"]*v_tick - Fraction(i, fps)) <= v_tick/2,
                 f"video timestamp discontinuity at frame {i}")

    fmt = dict(codec=audio["codec_name"], sample_rate_hz=int(audio["sample_rate"]),
               channels=audio["channels"])
    _require(fmt == target["audio"], "expected stereo AAC at 48000 Hz")
    a_tick, samples, rate = Fraction(audio["time_base"]), 0, fmt["sample_rate_hz"]
    for frame in probe["frames"]:
        if frame["media_type"] == "audio":
            _require(abs(frame["best_effort_timestamp"]*a_tick - Fraction(samples, rate)) <= a_tick/2,
                     f"audio timestamp discontinuity at sample {samples}")
            samples += frame["nb_samples"]
    # The final AAC packet can include up to one block of padding.
    audio_sec = float(audio["duration"])
    _require(samples > 0 and abs(samples/rate-audio_sec) <= 1024/rate + .001
             and min(abs(audio_sec-duration), abs(audio_sec-target["duration_sec"])) <= 1024/rate + .001,
             f"incomplete audio track ({audio_sec}s, {samples} decoded samples per channel)")
    _require(abs(float(probe["format"]["duration"]) - max(duration, audio_sec)) < .002,
             "unexpected MP4 container duration")

    progress = _command([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-err_detect", "explode", "-i", str(path),
        "-map", "0:v:0", "-map", "0:a:0", "-fps_mode", "passthrough", "-nostats",
        "-progress", "pipe:1", "-f", "null", "-",
    ], timeout)
    last = dict(line.split("=", 1) for line in progress.splitlines() if "=" in line)
    _require(last.get("progress") == "end" and int(last["frame"]) == frames
             and int(last.get("dup_frames", 0)) == int(last.get("drop_frames", 0)) == 0,
             "FFmpeg decode did not finish with every video frame")
    _require(_digest(path) == digest, "MP4 changed during validation")
    return aspect, dict(sha256=digest, bytes=path.stat().st_size, width=size[0], height=size[1],
                        codec=video["codec_name"], pixel_format=video["pix_fmt"], fps=fps,
                        frames=len(v_frames), duration_sec=duration, full_decode=True,
                        audio=dict(**fmt, duration_sec=audio_sec, samples_per_channel=samples))


def verify_video(video_dir: Path, spec: dict) -> dict:
    """Use the full effective spec. Replace stale validation results even on a failed check."""
    root = Path(video_dir).resolve(strict=True)
    report = dict(passed=False, expected=None, files={})
    try:
        target = report["expected"] = _expected(spec)
        paths = sorted(p for folder in (root, root/"out") for p in folder.glob("*.mp4"))
        _require(len(paths) == len(target["aspects"]),
                 f"found {len(paths)} MP4s, expected {len(target['aspects'])}")
        for path in paths:
            rel = path.relative_to(root).as_posix()
            _require(path.is_file() and path.resolve().is_relative_to(root), f"invalid file {rel}")
            try:
                aspect, data = _inspect(path, target)
            except (ValueError, OSError, subprocess.TimeoutExpired, KeyError, TypeError, ZeroDivisionError) as e:
                raise ValueError(f"{rel} failed validation, {e}") from e
            _require(aspect not in report["files"], f"duplicate aspect {aspect}")
            report["files"][aspect] = dict(path=rel, **data)
        report["passed"] = True
    except (ValueError, OSError, TypeError, KeyError, OverflowError) as e:
        report["error"] = str(e).replace(str(root)+"/", "")
    with NamedTemporaryFile("w", dir=root, encoding="utf-8", delete=False) as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2, allow_nan=False)
        fp.write("\n")
    Path(fp.name).replace(root/"validation.json")
    if not report["passed"]:
        raise ValueError(report["error"])
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("video_dir", type=Path)
    cli.add_argument("--spec", type=Path, required=True)
    args = cli.parse_args()
    try:
        result = verify_video(args.video_dir, json.loads(args.spec.read_text(encoding="utf-8")))
    except (ValueError, OSError) as e:
        cli.error(str(e))
    print(f"Validated {len(result['files'])} MP4s in {args.video_dir}")

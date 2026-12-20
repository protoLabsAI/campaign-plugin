"""Master — every mp4 this plugin ships is Rec.709, and a check that proves it from the file.

**Colour.** A browser screenshot is sRGB. Converting it to YUV without naming a matrix uses
BT.601, and the stream goes out untagged or tagged ``bt470bg``. Players and platform transcoders
assume BT.709 for HD, so a brand orange shifts after upload (#72). Every encode here therefore
converts with the BT.709 matrix FIRST and then tags the frames (:data:`COLOR_FILTER`), and the
encoder writes the same tags into the H.264 VUI (:data:`ENCODE_TAGS`). Tagging alone would leave
BT.601 numbers labelled as BT.709, which is the same shift with a correct-looking probe.

**The check** (:func:`check`) reads a finished file with ffprobe and ffmpeg only. It reports the
web delivery preset (progressive H.264, yuv420p, limited-range Rec.709, square pixels, a
constant frame cadence, and AAC 48 kHz stereo starting with the picture when there is audio),
and compares the colour tags in the first coded H.264 header with the MP4 container's: a file can
report Rec.709 in the merged stream view while one of the two says "unspecified".

The checks are ported from Cinetic Studio's ``review.py`` (https://github.com/Leonxlnx/cinetic,
MIT License, Copyright (c) 2026 Leonxlnx). A failed check never fails a render: it comes back
as a warning on the reply and is stored on the asset as ``meta.master``.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

from . import deps

Runner = Callable[[list[str]], subprocess.CompletedProcess]

# Convert with the BT.709 matrix into limited range, THEN label the frames. ``scale`` reads the
# input's own tags (an untagged or JPEG source is BT.601), so old BT.601 takes convert too.
_TAG_FRAMES = "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
COLOR_FILTER = f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,{_TAG_FRAMES}"


def color_filter(scale: str = "") -> str:
    """:data:`COLOR_FILTER` with extra ``scale`` options folded into the same scaler (e.g.
    ``"1920:1080:flags=lanczos:in_range=pc"``), so a resize and the conversion are one pass."""
    if not scale:
        return COLOR_FILTER
    return f"scale={scale}:out_color_matrix=bt709:out_range=tv,format=yuv420p,{_TAG_FRAMES}"


ENCODE_TAGS = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]

VIDEO_PRESET = {
    "codec_name": "h264",
    "pix_fmt": "yuv420p",
    "color_range": "tv",
    "color_primaries": "bt709",
    "color_space": "bt709",
    "color_transfer": "bt709",
}
AUDIO_PRESET = {"codec_name": "aac", "channels": 2, "sample_rate": "48000"}
# H.264 / ISO-BMFF codes for limited-range Rec.709: primaries, transfer, matrix = 1, full range = 0.
HEADER_FIELDS = ("colour_primaries", "transfer_characteristics", "matrix_coefficients", "video_full_range_flag")
HEADER_WANT = dict(zip(HEADER_FIELDS, (1, 1, 1, 0)))
CADENCE_TOLERANCE = 0.15  # a frame step more than 15% off 1/fps is irregular
TIMEOUT_S = 120

_TRACE = re.compile(r"^\[trace_headers @ [^]]+\]\s+\d+\s+(\w+)\s+[01]+\s+=\s+(\d+)\s*$")
_NCLX = re.compile(r"\] (nclx|nclc): pri (\d+) trc (\d+) matrix (\d+)(?: full (\d+))?")


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_S)


def frame_rate(value: Any) -> float:
    """ffprobe's ``"num/den"`` → frames a second; anything unreadable → 0.0."""
    try:
        num, _, den = str(value).partition("/")
        return float(num) / float(den or 1) if float(den or 1) else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def preset_problems(
    video: dict[str, Any] | None, audio: dict[str, Any] | None, offset_s: float, fps: float
) -> list[str]:
    """The web preset's stream fields, as readable problems."""
    out: list[str] = []
    if not video:
        return ["no video stream"]
    for key, want in VIDEO_PRESET.items():
        if video.get(key) != want:
            out.append(f"video {key} is {video.get(key) or 'unspecified'}, expected {want}")
    order = video.get("field_order")
    if order not in (None, "", "progressive", "unknown"):
        out.append(f"video is interlaced ({order}), expected progressive")
    sar = video.get("sample_aspect_ratio")
    if sar not in (None, "", "1:1", "0:1"):
        out.append(f"pixels aren't square (sample aspect {sar})")
    if audio:
        for key, want in AUDIO_PRESET.items():
            if audio.get(key) != want:
                out.append(f"audio {key} is {audio.get(key) or 'unspecified'}, expected {want}")
        if fps and abs(offset_s) > 0.55 / fps:
            out.append(f"audio starts {1000 * offset_s:+.0f} ms from the first picture")
    return out


def irregular_steps(pts: list[float], fps: float) -> list[int]:
    """Indices (presentation order) whose step from the previous frame is off 1/fps."""
    if not fps:
        return []
    pts = sorted(pts)
    return [i for i in range(1, len(pts)) if abs((pts[i] - pts[i - 1]) * fps - 1) > CADENCE_TOLERANCE]


def parse_headers(trace: str) -> tuple[dict[str, int], dict[str, int]]:
    """(first coded H.264 header, MP4 colour box) colour codes from an ffmpeg trace log."""
    coded: dict[str, int] = {}
    container: dict[str, int] = {}
    for line in trace.splitlines():
        if "trace_headers @" in line:
            hit = _TRACE.match(line)
            if hit and hit[1] in HEADER_FIELDS:
                coded.setdefault(hit[1], int(hit[2]))
        elif line.startswith("[mov,"):
            hit = _NCLX.search(line)
            if hit:
                for key, raw in zip(HEADER_FIELDS, hit.groups()[1:]):
                    if raw is not None:
                        container.setdefault(key, int(raw))
    return coded, container


def header_problems(coded: dict[str, int], container: dict[str, int]) -> tuple[list[str], bool]:
    """(problems, complete): a coded header or container box that isn't limited Rec.709."""
    out = []
    for side, tags in (("the H.264 header", coded), ("the MP4 colour box", container)):
        wrong = [f"{k}={v}" for k, v in tags.items() if v != HEADER_WANT[k]]
        if wrong:
            out.append(f"{side} isn't limited Rec.709 ({', '.join(wrong)})")
    complete = set(coded) == set(HEADER_FIELDS) and set(container) == set(HEADER_FIELDS)
    return out, complete


def check(path: str | Path, runner: Runner | None = None) -> dict[str, Any]:
    """Measure a finished mp4. ``{measured, ok, problems, fps, frames, irregular, headers, coverage}``.
    ``measured`` is False (with a ``reason``) when ffprobe can't read it; nothing raises."""
    runner = runner or _default_runner
    fp, ff = deps.ffprobe(), deps.ffmpeg()
    p = Path(path)
    if not fp or not p.exists():
        return {"measured": False, "reason": "ffprobe isn't available" if not fp else f"{p.name} doesn't exist"}
    try:
        res = runner([fp, "-v", "error", "-show_streams", "-of", "json", str(p)])
        streams = json.loads(res.stdout or "{}").get("streams") or []
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as e:
        return {"measured": False, "reason": f"ffprobe couldn't read {p.name}: {e}"}
    if not streams:
        return {"measured": False, "reason": f"ffprobe found no media streams in {p.name}"}
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fps = frame_rate((video or {}).get("avg_frame_rate")) or frame_rate((video or {}).get("r_frame_rate"))
    offset = 0.0
    if video and audio:
        offset = float(audio.get("start_time") or 0) - float(video.get("start_time") or 0)
    problems = preset_problems(video, audio, offset, fps)

    pts: list[float] = []
    try:
        res = runner([fp, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(p)])  # fmt: skip
        for tok in (res.stdout or "").split():
            try:
                pts.append(float(tok.strip(",")))
            except ValueError:
                pass
    except (subprocess.SubprocessError, OSError):
        pass
    irregular = irregular_steps(pts, fps)
    if irregular:
        problems.append(f"{len(irregular)} frame steps aren't 1/{fps:g} s (first at frame {irregular[0]})")

    coded: dict[str, int] = {}
    container: dict[str, int] = {}
    complete = False
    if ff and video and video.get("codec_name") == "h264":
        cmd = [
            ff, "-nostdin", "-hide_banner", "-loglevel", "trace", "-threads", "1", "-i", str(p.resolve()),
            "-map", "0:v:0", "-frames:v", "1", "-an", "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-",
        ]  # fmt: skip
        try:
            res = runner(cmd)
            coded, container = parse_headers(res.stderr or "")
        except (subprocess.SubprocessError, OSError):
            pass
        hp, complete = header_problems(coded, container)
        problems += hp
    return {
        "measured": True,
        "ok": not problems,
        "problems": problems,
        "fps": round(fps, 3),
        "frames": len(pts),
        "irregular": irregular[:20],
        "audio": bool(audio),
        "headers": {"coded": coded, "container": container},
        # Some ffmpeg builds print only the merged tags; say so instead of passing on silence.
        "coverage": "full" if complete else "partial: the coded header or colour box wasn't readable",
    }


def summary_line(result: dict[str, Any]) -> str:
    """One line for a render reply."""
    if not result or not result.get("measured"):
        return f"master: not checked ({(result or {}).get('reason') or 'no file'})"
    if result["ok"]:
        sound = ", AAC 48 kHz stereo" if result.get("audio") else ", silent"
        partial = "" if result.get("coverage") == "full" else " (colour headers partly unreadable)"
        return f"master ✓ H.264 yuv420p, Rec.709 limited range, square pixels, constant {result['fps']:g} fps{sound}{partial}"
    return "⚠ master: " + "; ".join(result["problems"][:4]) + (" …" if len(result["problems"]) > 4 else "")

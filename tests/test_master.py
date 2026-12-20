"""master.py — Rec.709 conversion on every encode, and the check that proves it from the file (#72)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from campaign import deps, master, render
from conftest import have_ffmpeg

TRACE_709 = """\
[mov,mp4,m4a,3gp,3g2,mj2 @ 0x9eb408000] nclx: pri 1 trc 1 matrix 1 full 0
[trace_headers @ 0x9eb400050] 85          video_full_range_flag                                       0 = 0
[trace_headers @ 0x9eb400050] 87          colour_primaries                                     00000001 = 1
[trace_headers @ 0x9eb400050] 95          transfer_characteristics                             00000001 = 1
[trace_headers @ 0x9eb400050] 103         matrix_coefficients                                  00000001 = 1
"""

GOOD_VIDEO = {
    "codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "color_range": "tv",
    "color_primaries": "bt709", "color_space": "bt709", "color_transfer": "bt709",
    "field_order": "progressive", "sample_aspect_ratio": "1:1", "avg_frame_rate": "30/1", "start_time": "0.000000",
}  # fmt: skip


# ── pure pieces ──────────────────────────────────────────────────────────────
def test_parse_headers_reads_the_coded_header_and_the_colour_box():
    coded, container = master.parse_headers(TRACE_709)
    assert coded == container == master.HEADER_WANT
    assert master.header_problems(coded, container) == ([], True)


def test_a_bt601_coded_header_behind_a_709_box_is_named():
    bt601 = "matrix_coefficients                                  00000110 = 6"
    trace = TRACE_709.replace("matrix_coefficients                                  00000001 = 1", bt601)
    coded, container = master.parse_headers(trace)
    assert coded["matrix_coefficients"] == 6 and coded["transfer_characteristics"] == 1
    problems, complete = master.header_problems(coded, container)
    assert complete and problems == ["the H.264 header isn't limited Rec.709 (matrix_coefficients=6)"]


def test_preset_names_each_wrong_field():
    bad = {**GOOD_VIDEO, "color_space": "bt470bg", "pix_fmt": "yuvj420p", "sample_aspect_ratio": "4:3"}
    problems = master.preset_problems(bad, None, 0.0, 30)
    assert "video color_space is bt470bg, expected bt709" in problems
    assert "video pix_fmt is yuvj420p, expected yuv420p" in problems
    assert any("square" in p for p in problems)
    assert master.preset_problems(GOOD_VIDEO, None, 0.0, 30) == []


def test_audio_must_be_aac_48k_stereo_and_start_with_the_picture():
    audio = {"codec_type": "audio", "codec_name": "aac", "channels": 1, "sample_rate": "44100"}
    problems = master.preset_problems(GOOD_VIDEO, audio, 0.05, 30)
    assert "audio channels is 1, expected 2" in problems and "audio sample_rate is 44100, expected 48000" in problems
    assert "audio starts +50 ms from the first picture" in problems
    ok = {"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "48000"}
    assert master.preset_problems(GOOD_VIDEO, ok, 0.01, 30) == []


def test_irregular_steps_find_a_dropped_frame_in_presentation_order():
    pts = [0, 2 / 30, 1 / 30, 3 / 30, 5 / 30, 6 / 30]  # decode order; frame 4 missing
    assert master.irregular_steps(pts, 30) == [4]
    assert master.irregular_steps([i / 60 for i in range(120)], 60) == []


def test_check_with_a_fake_runner(tmp_path, monkeypatch):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(deps, "ffprobe", lambda: "ffprobe")
    monkeypatch.setattr(deps, "ffmpeg", lambda: "ffmpeg")

    def runner(cmd):
        if "-show_streams" in cmd:
            out = json.dumps({"streams": [GOOD_VIDEO]})
        elif "packet=pts_time" in cmd:
            out = "\n".join(f"{i / 30:.6f}" for i in range(90))
        else:
            return subprocess.CompletedProcess(cmd, 0, "", TRACE_709)
        return subprocess.CompletedProcess(cmd, 0, out, "")

    r = master.check(clip, runner)
    assert r["measured"] and r["ok"] and r["frames"] == 90 and r["coverage"] == "full"
    assert master.summary_line(r).startswith("master ✓ H.264 yuv420p, Rec.709")


def test_check_never_raises_on_an_unreadable_file(tmp_path, monkeypatch):
    monkeypatch.setattr(deps, "ffprobe", lambda: "ffprobe")
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")
    r = master.check(junk, lambda cmd: subprocess.CompletedProcess(cmd, 1, "{}", "Invalid data"))
    assert r == {"measured": False, "reason": "ffprobe found no media streams in junk.mp4"}
    assert master.summary_line(r).startswith("master: not checked")
    assert master.check(tmp_path / "missing.mp4")["measured"] is False


def test_color_filter_folds_a_resize_into_the_same_scaler():
    f = master.color_filter("1920:1080:flags=lanczos")
    assert f.startswith("scale=1920:1080:flags=lanczos:out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=")
    assert master.color_filter() == master.COLOR_FILTER


def test_crf_above_the_floor_warns_and_60fps_takes_render_at_60():
    spec = render.normalize_output({"name": "a", "format": "mp4", "crf": 23}, {}, 10.0)
    assert any("crf 23 is above the deliverable floor" in w for w in spec["warnings"])
    assert not render.normalize_output({"name": "a", "format": "mp4"}, {}, 10.0)["warnings"]
    assert render.default_fps({"fps": 60.0}) == 60 and render.default_fps({"fps": 59.94}) == 60
    assert render.default_fps({"fps": 30}) == 30 and render.default_fps({}) == 30


# ── the real thing ───────────────────────────────────────────────────────────
def _rgb(path: Path, t: float = 0.5) -> tuple[int, int, int]:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-vf", "crop=8:8:40:40,scale=1:1",
         "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return raw[0], raw[1], raw[2]


@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
def test_real_render_of_an_untagged_bt601_take_is_a_passing_rec709_master(tmp_path, monkeypatch):
    """The A/B #72 asks for: a brand colour through an old-style (BT.601, untagged) take and a
    caption-free render comes out tagged Rec.709 with the same colour, and the check passes."""
    monkeypatch.setattr(deps, "ffmpeg", lambda: shutil.which("ffmpeg"))
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))
    brand = (0xFF, 0x6A, 0x00)
    take = tmp_path / "take.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xff6a00:s=320x180:r=60:d=2",
         "-vf", "format=yuv420p", "-c:v", "libx264", "-crf", "10", str(take)],
        check=True,
    )  # fmt: skip
    before = master.check(take)
    assert before["measured"] and not before["ok"], "an untagged take fails the preset"
    source = render.probe(take)
    assert render.default_fps(source) == 60
    spec = render.normalize_output({"name": "clip", "format": "mp4"}, {}, source["duration_s"])
    r = render.render_output(take, tmp_path / "out", spec, marks={}, source=source)
    assert r["fps"] == 60
    after = master.check(r["path"])
    assert after["ok"], after["problems"]
    assert after["fps"] == 60 and after["frames"] >= 110
    got = _rgb(Path(r["path"]))
    assert all(abs(a - b) <= 6 for a, b in zip(got, brand)), got


def test_a_capped_60fps_render_stays_at_30():
    assert render.default_fps({"fps": 60.0}, capped=True) == 30
    assert render.default_fps({"fps": 60.0}) == 60


def test_a_failing_master_fails_the_produce_gate(tmp_path, monkeypatch):
    from campaign import produce

    from test_produce import World, _start

    monkeypatch.setattr(produce.render, "probe", lambda p, *a: {"width": 2560, "height": 1440, "duration_s": 89.6,
                                                                "size_bytes": 10})  # fmt: skip
    w = World(tmp_path)
    bad = {"measured": True, "ok": False, "problems": ["video color_space is bt470bg, expected bt709"], "fps": 30}
    hooks = w.hooks()
    hooks.master = lambda path: bad
    job = _start(w, hooks=hooks)
    gate = next(g for g in job["gates"] if g["id"] == "master")
    assert gate["ok"] is False and "bt470bg" in gate["detail"]
    assert job["status"] == "needs_review"


@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
def test_real_campaign_render_stores_the_master_check_on_the_asset(tmp_path, monkeypatch, registry):
    import campaign
    from campaign import paths, store

    monkeypatch.setattr(deps, "ffmpeg", lambda: shutil.which("ffmpeg"))
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))
    campaign.register(registry)
    c = store.create_campaign("Launch")
    take = paths.campaign_dir(c["id"], "Launch") / "take.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=3",
         "-pix_fmt", "yuv420p", "-c:v", "libx264", str(take)],
        check=True,
    )  # fmt: skip
    a = store.add_asset(c["id"], "clip", "take", path=str(take), status="captured")
    out = registry.tool("campaign_render").invoke(
        {"asset_id": a["id"], "outputs": [{"name": "c", "format": "mp4", "bookends": "none"}]}
    )
    assert "master ✓ H.264 yuv420p, Rec.709" in out, out
    clip = next(x for x in store.list_assets(c["id"]) if x["id"] != a["id"] and x["kind"] == "clip")
    assert clip["meta"]["master"]["ok"] is True and clip["meta"]["master"]["fps"] == 30


@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
def test_real_caption_accent_keeps_its_colour_on_a_rec709_take(tmp_path, monkeypatch):
    """A caption PNG (RGB) overlaid on a BT.709 take must not go through a BT.601 conversion."""
    from campaign import captions, montage
    from conftest import have_chromium

    ff = shutil.which("ffmpeg")
    monkeypatch.setattr(deps, "ffmpeg", lambda: ff)
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))
    look = {"colors": {"bg": "#101010", "fg": "#ffffff", "accent": "#ff6a00"}, "fonts": {}}
    if "drawtext" in montage.ffmpeg_filters(ff) and montage.find_font()[0]:
        art = captions.Art(tmp_path / "art", engine="auto", look=look)
    elif have_chromium():
        art = captions.Art(tmp_path / "art", engine="html", look=look)
    else:
        pytest.skip("neither drawtext nor Chromium — captions can't be drawn here")
    take = tmp_path / "take.mp4"
    subprocess.run(
        [ff, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x202020:s=640x360:r=30:d=3", "-vf",
         master.COLOR_FILTER, "-c:v", "libx264", "-crf", "10", *master.ENCODE_TAGS, str(take)],
        check=True,
    )  # fmt: skip
    source = render.probe(take)
    spec = render.normalize_output(
        {"name": "cap", "format": "mp4", "bookends": "none", "captions": [{"text": "Colour", "start": 0.2, "end": 2.8}]},
        {}, source["duration_s"],
    )  # fmt: skip
    r = render.render_output(take, tmp_path / "out", spec, marks={}, source=source, caption_art=art)
    g = captions.geometry(640, 360, 1)
    x, y = g["x"] - g["pad"] - g["bar"] + 1, g["y"] + g["size"] // 2
    raw = subprocess.run(
        [ff, "-v", "error", "-ss", "1.5", "-i", r["path"], "-frames:v", "1", "-vf", f"crop=2:2:{x // 2 * 2}:{y // 2 * 2},scale=1:1",
         "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    assert all(abs(a - b) <= 10 for a, b in zip(raw[:3], (0xFF, 0x6A, 0x00))), tuple(raw[:3])

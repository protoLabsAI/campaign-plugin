"""Render: ffmpeg command building + the size ladders (fake runner), and one real render."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from campaign import deps, master, render, shotscript
from conftest import have_ffmpeg

MARKS = {"start": 1.0, "typed": 3.0, "dialog": 7.0, "end": 9.0}


class FakeFF:
    """Pretends to be ffmpeg/ffprobe: ffmpeg writes its output at the next queued size."""

    def __init__(self, sizes=(), probe=None):
        self.sizes = list(sizes)
        self.cmds: list[list[str]] = []
        self.probe = probe or {"width": 1280, "height": 800, "duration": "8.0"}

    def __call__(self, cmd):
        self.cmds.append(cmd)
        if cmd[0].endswith("ffprobe"):
            out = {
                "streams": [
                    {"width": self.probe["width"], "height": self.probe["height"], "duration": self.probe["duration"]}
                ]
            }
            return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")
        dst = Path(cmd[-1])
        dst.write_bytes(b"0" * (self.sizes.pop(0) if self.sizes else 1000))
        return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.fixture(autouse=True)
def fake_bins(monkeypatch):
    monkeypatch.setattr(deps, "ffmpeg", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(deps, "ffprobe", lambda: "/usr/bin/ffprobe")


def _spec(**kw):
    base = {"name": "hero", "format": "mp4"}
    base.update(kw)
    return render.normalize_output(base, MARKS, 10.0)


def test_times_resolve_from_marks_or_seconds():
    assert render.resolve_time("typed", MARKS, "x") == 3.0
    assert render.resolve_time("mark:dialog", MARKS, "x") == 7.0
    assert render.resolve_time(2.5, MARKS, "x") == 2.5
    assert render.resolve_time("4", MARKS, "x") == 4.0
    with pytest.raises(render.RenderError, match="marks: dialog, end, start, typed"):
        render.resolve_time("nope", MARKS, "x")


def test_segments_split_around_speed_ramps():
    segs = render.segments(1.0, 9.0, [(3.0, 7.0, 4.0)])
    assert segs == [(1.0, 3.0, 1.0), (3.0, 7.0, 4.0), (7.0, 9.0, 1.0)]
    assert render.segments(0.0, None, []) == [(0.0, None, 1.0)]


def test_spec_validation():
    with pytest.raises(render.RenderError, match="format"):
        _spec(format="mov")
    with pytest.raises(render.RenderError, match="end"):
        _spec(start="dialog", end="typed")
    with pytest.raises(render.RenderError, match="overlap"):
        _spec(speed=[{"from": 1, "to": 5, "factor": 2}, {"from": 4, "to": 6, "factor": 2}])
    with pytest.raises(render.RenderError, match="unknown limit"):
        _spec(limit="nope")
    with pytest.raises(render.RenderError, match="past the end"):
        _spec(start=12)
    s = _spec(
        limit="github_attachment_video_free", max_bytes=8_000_000, crop={"x": 0, "y": 0, "width": 1001, "height": 601}
    )
    assert s["max_bytes"] == 8_000_000, "the tighter of max_bytes and the limit wins"
    assert s["crop"]["width"] == 1000 and s["crop"]["height"] == 600, "crop dims forced even"


def test_clips_are_continuous_by_default_so_steep_ramps_are_flagged_as_jump_cuts():
    # Operator feedback on real launch clips: "too many cut frames, missing chunks of action".
    # The timeline has no interior cuts; a steep ramp is the one way left to skip action. It is
    # flagged, not refused, so every factor in 0.25..32 that was valid before still renders.
    s = _spec(speed=[{"from": "typed", "to": "dialog", "factor": 4, "ease": True}])
    assert s["continuous"] is True and s["ramps"] == [(3.0, 7.0, 4.0)] and s["warnings"] == []
    steep = _spec(speed=[{"from": "typed", "to": "dialog", "factor": 8, "ease": 0.5}])
    assert steep["ramps"] == [(3.0, 7.0, 8.0)], "still valid, still rendered"
    assert len(steep["warnings"]) == 1 and "jump cut" in steep["warnings"][0] and "3.00–7.00s" in steep["warnings"][0]
    assert "ease smooths the edges" in steep["warnings"][0]
    lapse = _spec(continuous=False, speed=[{"from": "typed", "to": "dialog", "factor": 32}])
    assert lapse["ramps"] == [(3.0, 7.0, 32.0)] and lapse["warnings"] == [], "an explicit time-lapse is silent"
    with pytest.raises(render.RenderError, match="continuous must be true or false"):
        _spec(continuous="no")
    segs = render.segments(s["start"], s["end"], s["ramps"], s["eases"])
    assert all(p[1] == q[0] for p, q in zip(segs, segs[1:])), "no gap between pieces"


def test_a_jump_cut_warning_reaches_the_render_report_without_blocking(tmp_path):
    ff = FakeFF()
    s = _spec(speed=[{"from": "typed", "to": "dialog", "factor": 8}])
    r = render.render_output("in.webm", tmp_path, s, marks=MARKS, source={"width": 1280}, runner=ff)
    assert r["violations"] == [] and r["warnings"] and "jump cut" in r["warnings"][0]


def test_filter_graph_trims_once_remaps_ramps_crops_and_scales():
    s = _spec(
        start="start",
        end="end",
        speed=[{"from": "typed", "to": "dialog", "factor": 4}],
        crop={"x": 10, "y": 20, "width": 800, "height": 600},
    )
    fc = render.timeline_filter(render.segments(s["start"], s["end"], s["ramps"]), s["crop"], 640)
    # One trim (continuous — no interior cut, no concat), one setpts remap of the source clock.
    assert fc.startswith("[0:v]trim=start=1:end=9,setpts='(if(lt(T,(3.000000000)),")
    assert "split" not in fc and "concat" not in fc
    assert "(T-(3.000000000))/(4.000000000)" in fc, "the ramp's span runs at 1/4"
    assert fc.endswith(")/TB',crop=800:600:10:20,scale=640:-2:flags=lanczos[base]")
    plain = render.timeline_filter(render.segments(1.0, 9.0, []), None, None)
    assert plain == "[0:v]trim=start=1:end=9,setpts=PTS-STARTPTS[base]"


# ── eased ramps (v0.3.4) ─────────────────────────────────────────────────────
def test_an_unEased_steep_ramp_is_flagged_as_abrupt_and_ease_silences_it():
    abrupt = _spec(speed=[{"from": "typed", "to": "dialog", "factor": 3}])
    assert len(abrupt["warnings"]) == 1 and "starts and stops abruptly" in abrupt["warnings"][0]
    assert "ease: true" in abrupt["warnings"][0]
    assert _spec(speed=[{"from": "typed", "to": "dialog", "factor": 1.5}])["warnings"] == [], "a gentle run speed"
    assert "abruptly" in _spec(speed=[{"from": "typed", "to": "dialog", "factor": 0.5}])["warnings"][0], "slow-mo too"
    assert _spec(speed=[{"from": "typed", "to": "dialog", "factor": 3, "ease": 0.3}])["warnings"] == []
    lapse = _spec(continuous=False, speed=[{"from": "typed", "to": "dialog", "factor": 3}])
    assert lapse["warnings"] == [], "an explicit time-lapse is silent"


@pytest.mark.parametrize(
    "ease, want", [(True, render.DEFAULT_EASE_S), ("true", render.DEFAULT_EASE_S), (0.25, 0.25), (False, 0.0),
                   (None, 0.0), (0, 0.0), (9.0, 2.0)],
)  # fmt: skip
def test_ease_parses_true_or_seconds_and_clamps_to_half_the_ramp(ease, want):
    s = _spec(speed=[{"from": "typed", "to": "dialog", "factor": 2, "ease": ease}])
    assert s["eases"] == [want]


@pytest.mark.parametrize("ease", ["fast", -0.1, 11, float("nan")])
def test_bad_ease_is_refused(ease):
    with pytest.raises(render.RenderError, match="ease"):
        _spec(speed=[{"from": "typed", "to": "dialog", "factor": 2, "ease": ease}])


def test_eases_follow_their_ramps_when_ramps_are_sorted():
    s = _spec(speed=[{"from": 5, "to": 8, "factor": 2, "ease": 0.3}, {"from": 1, "to": 3, "factor": 3}])
    assert s["ramps"] == [(1.0, 3.0, 3.0), (5.0, 8.0, 2.0)] and s["eases"] == [0.0, 0.3]
    segs = render.segments(0.0, 9.0, s["ramps"], s["eases"])
    assert segs == [(0.0, 1.0, 1.0), (1.0, 3.0, 3.0), (3.0, 5.0, 1.0), (5.0, 8.0, 2.0, 0.3), (8.0, 9.0, 1.0)]


@pytest.mark.parametrize("factor, ease", [(4.0, 0.4), (2.0, 1.0), (8.0, 0.5), (0.5, 0.4), (3.0, 2.0)])
def test_eased_time_is_monotonic_continuous_and_of_the_expected_duration(factor, ease):
    L = 4.0
    ts = [i / 1000 for i in range(0, 4501)]
    tau = [render.eased_time(t, L, factor, ease) for t in ts]
    assert all(b > a for a, b in zip(tau, tau[1:])), "strictly increasing — no frame reordered or merged"
    assert render.eased_time(L, L, factor, ease) == pytest.approx(L / factor + ease * (1 - 1 / factor))
    for joint in (ease, L - ease, L):  # the curve joins up at every branch
        assert render.eased_time(joint - 1e-9, L, factor, ease) == pytest.approx(
            render.eased_time(joint + 1e-9, L, factor, ease), abs=1e-6
        )
    rate = [(b - a) / 0.001 for a, b in zip(tau, tau[1:])]
    lo, hi = sorted((1.0, 1 / factor))
    assert all(lo - 1e-6 <= r <= hi + 1e-6 for r in rate[:4000]), "the rate only ever moves between 1× and the ramp's"
    assert max(abs(b - a) for a, b in zip(rate, rate[1:])) < 0.05, "no step in the rate: it eases"


def _eval_setpts(expr: str, t: float, tb: float = 1 / 1000) -> float:
    """Evaluate a remap expression the way ffmpeg's setpts does: ``T`` is the frame's time in
    SECONDS, the result is in timebase units (hence the trailing ``/TB``). Returns seconds."""
    assert set(re.findall(r"[A-Za-z_]+", expr)) <= {"if", "lt", "pow", "T", "TB"}, expr
    py = expr.replace("if(", "_if(").replace("lt(", "_lt(")
    env = {"_if": lambda c, a, b: a if c else b, "_lt": lambda a, b: a < b, "pow": pow, "T": t, "TB": tb}
    return eval(py, {"__builtins__": {}}, env) * tb  # noqa: S307 — our own generated arithmetic


@pytest.mark.parametrize("factor, ease", [(4.0, 0.4), (0.25, 0.5), (3.0, 1.0)])
def test_the_ffmpeg_expression_and_the_python_curve_agree(factor, ease):
    """eased_time (Python) and ease_expr/remap_expr (the ffmpeg string) are one curve, twice."""
    piece = render.ease_expr(2.0, factor, ease)
    for i in range(0, 260):
        t = i / 100
        assert _eval_setpts(piece, t) == pytest.approx(render.eased_time(t, 2.0, factor, ease), abs=1e-7)
    segs = render.segments(0.5, 9.0, [(1.0, 3.0, factor), (4.0, 6.0, 2.0), (7.0, 8.5, 0.5)], [ease, 0.3, 0.0])
    whole = render.remap_expr(segs)
    for i in range(50, 900):
        t = i / 100
        assert _eval_setpts(whole, t, tb=1 / 90000) == pytest.approx(render.timeline_time(segs, t), abs=1e-6)


def test_an_eased_ramp_is_a_quoted_setpts_remap_and_its_duration_adds_up():
    s = _spec(start="start", end="end", speed=[{"from": "typed", "to": "dialog", "factor": 4, "ease": 0.5}])
    segs = render.segments(s["start"], s["end"], s["ramps"], s["eases"])
    assert segs == [(1.0, 3.0, 1.0), (3.0, 7.0, 4.0, 0.5), (7.0, 9.0, 1.0)]
    fc = render.timeline_filter(segs, None, None)
    assert fc.startswith("[0:v]trim=start=1:end=9,setpts='(") and fc.endswith(")/TB'[base]")
    assert "pow(" in fc and "/(4.000000000)" not in fc, "the eased piece follows the curve, not a flat 1/4"
    # Every boundary lands at the sum of the earlier pieces' computed durations.
    assert render.timeline_time(segs, 3.0) == pytest.approx(2.0)
    assert render.timeline_time(segs, 7.0) == pytest.approx(2 + 1 + 0.5 * 0.75)
    assert render.timeline_duration(segs) == pytest.approx(2 + (1 + 0.5 * 0.75) + 2)
    plain = render.segments(s["start"], s["end"], s["ramps"])
    assert render.timeline_duration(plain) == pytest.approx(5.0)


def test_mp4_command_is_h264_yuv420p_faststart():
    cmd = render.mp4_cmd("ffmpeg", "in.webm", "out.mp4", "[0:v]null[base]", crf=23, fps=30)
    joined = " ".join(cmd)
    for flag in ("-c:v libx264", "-pix_fmt yuv420p", "-movflags +faststart", "-crf 23", "-an"):
        assert flag in joined
    assert "fps=30," + master.COLOR_FILTER + "[out]" in joined
    assert "-color_primaries bt709 -color_trc bt709 -colorspace bt709 -color_range tv" in joined


def test_gif_command_uses_palettegen_and_paletteuse():
    joined = " ".join(render.gif_cmd("ffmpeg", "in.webm", "out.gif", "[0:v]null[base]", fps=12))
    assert "palettegen=stats_mode=diff" in joined and "paletteuse=dither=bayer" in joined and "fps=12" in joined


def test_mp4_ladder_steps_crf_then_width_until_it_fits(tmp_path):
    ff = FakeFF(sizes=[12_000_000, 11_000_000, 9_500_000])
    s = _spec(limit="github_attachment_video_free")
    r = render.render_output("in.webm", tmp_path, s, marks=MARKS, source={"width": 2560}, runner=ff)
    assert [a["crf"] for a in r["attempts"]] == [16, 20, 24]
    assert r["violations"] == [] and r["size_bytes"] == 9_500_000
    assert any("quality traded" in w and "crf 16 → 24" in w for w in r["warnings"]), r["warnings"]
    assert ladder_monotonic(render.mp4_ladder(23, None, 2560))


def ladder_monotonic(ladder):
    return all(b[0] >= a[0] or (b[1] or 0) < (a[1] or 0) for a, b in zip(ladder, ladder[1:]))


def test_gif_ladder_steps_fps_then_width(tmp_path):
    ff = FakeFF(sizes=[30_000_000, 20_000_000, 9_000_000])
    s = _spec(format="gif", limit="github_attachment_image", width=1280)
    r = render.render_output("in.webm", tmp_path, s, marks=MARKS, source={"width": 2560}, runner=ff)
    assert [(a["fps"], a["width"]) for a in r["attempts"]] == [(15.0, 1280), (12, 1280), (12, 1088)]
    assert r["violations"] == []


def test_an_output_that_never_fits_is_reported_not_hidden(tmp_path):
    ff = FakeFF(sizes=[50_000_000] * 20)
    s = _spec(format="gif", limit="github_attachment_image")
    r = render.render_output("in.webm", tmp_path, s, marks=MARKS, source={"width": 1280}, runner=ff)
    assert len(r["attempts"]) == len(render.gif_ladder(None, None, 1280))
    assert r["violations"] and "still over the 10.00 MB ceiling" in r["violations"][0]


def test_no_ceiling_means_one_attempt(tmp_path):
    ff = FakeFF(sizes=[99_000_000])
    r = render.render_output("in.webm", tmp_path, _spec(), marks=MARKS, source={"width": 1280}, runner=ff)
    assert len(r["attempts"]) == 1 and r["violations"] == []


def test_poster_seeks_to_its_mark(tmp_path):
    ff = FakeFF()
    s = _spec(format="poster", at="dialog", width=1280)
    r = render.render_output("in.webm", tmp_path, s, marks=MARKS, source={"width": 2560}, runner=ff)
    cmd = ff.cmds[0]
    assert cmd[cmd.index("-ss") + 1] == "7" and "-frames:v" in cmd and r["path"].endswith("hero.png")


def test_ffmpeg_failure_surfaces_its_stderr(tmp_path):
    def broken(cmd):
        return subprocess.CompletedProcess(cmd, 1, "", "line1\nInvalid argument")

    with pytest.raises(render.RenderError, match="Invalid argument"):
        render.render_output("in.webm", tmp_path, _spec(), marks=MARKS, source={}, runner=broken)


def test_missing_ffmpeg_is_actionable(tmp_path, monkeypatch):
    monkeypatch.setattr(deps, "ffmpeg", lambda: None)
    with pytest.raises(render.RenderError, match="ffmpeg isn't on PATH"):
        render.render_output("in.webm", tmp_path, _spec(), marks=MARKS, source={})


# ── the real thing ───────────────────────────────────────────────────────────
@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
def test_real_render_of_a_tiny_take(tmp_path, monkeypatch):
    import shutil

    monkeypatch.setattr(deps, "ffmpeg", lambda: shutil.which("ffmpeg"))
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))
    src = tmp_path / "take.webm"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x400:rate=25", "-t", "4",
         "-c:v", "libvpx-vp9", "-b:v", "300k", str(src)],
        check=True,
    )  # fmt: skip
    marks = {"a": 0.5, "b": 1.5, "c": 3.5}
    source = render.probe(src)
    assert source["width"] == 640 and 3.5 < source["duration_s"] <= 4.1
    out = tmp_path / "out"
    mp4 = render.render_output(
        src, out, render.normalize_output({"name": "clip", "format": "mp4", "start": "a", "end": "c",
                                           "speed": [{"from": "b", "to": "c", "factor": 4}],
                                           "limit": "github_attachment_video_free"}, marks, source["duration_s"]),
        marks=marks, source=source,
    )  # fmt: skip
    # 1s at 1× + 2s at 4× = 1.5s
    assert 1.3 <= mp4["duration_s"] <= 1.7 and mp4["violations"] == []
    gif = render.render_output(
        src,
        out,
        render.normalize_output(
            {"name": "loop", "format": "gif", "width": 320, "max_bytes": 400_000}, marks, source["duration_s"]
        ),
        marks=marks,
        source=source,
    )
    assert gif["width"] <= 320 and gif["size_bytes"] <= 400_000 and gif["violations"] == []
    poster = render.render_output(
        src,
        out,
        render.normalize_output({"name": "poster", "format": "poster", "at": "b"}, marks, source["duration_s"]),
        marks=marks,
        source=source,
    )
    assert Path(poster["path"]).read_bytes()[:4] == b"\x89PNG" and poster["width"] == 640


def _frame_times(ff: str, src: Path, fc: str) -> list[float]:
    """Every frame's output pts out of the timeline filter, before any fps resampling."""
    res = subprocess.run(
        [ff, "-hide_banner", "-y", "-i", str(src), "-filter_complex", f"{fc};[base]showinfo[out]",
         "-map", "[out]", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return [float(x) for x in re.findall(r"pts_time:(-?[0-9.]+)", res.stderr)]


@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
def test_real_eased_ramp_keeps_every_frame_in_order_and_lasts_as_computed(tmp_path, monkeypatch):
    import shutil

    ff = shutil.which("ffmpeg")
    monkeypatch.setattr(deps, "ffmpeg", lambda: ff)
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))
    src = tmp_path / "take.webm"
    subprocess.run(
        [ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x200:rate=25", "-t", "6",
         "-c:v", "libvpx-vp9", "-b:v", "200k", str(src)],
        check=True,
    )  # fmt: skip
    marks = {"a": 0.0, "b": 1.0, "c": 5.0, "d": 6.0}
    spec = render.normalize_output(
        {"name": "clip", "format": "mp4", "start": "a", "end": "d",
         "speed": [{"from": "b", "to": "c", "factor": 4, "ease": 0.5}]}, marks, 6.0,
    )  # fmt: skip
    assert spec["warnings"] == []
    segs = render.segments(spec["start"], spec["end"], spec["ramps"], spec["eases"])
    eased = _frame_times(ff, src, render.timeline_filter(segs, None, None))
    plain = _frame_times(ff, src, render.timeline_filter(render.segments(0.0, 6.0, spec["ramps"]), None, None))
    assert len(eased) == len(plain) == 150, "the remap drops no frame — only the later fps pass thins a ramp"
    assert all(b > a for a, b in zip(eased, eased[1:])), "monotonic timestamps"
    want = render.timeline_duration(segs)  # 1 + (4/4 + 0.5·0.75) + 1 = 3.375
    assert want == pytest.approx(3.375)
    assert eased[-1] + 0.04 == pytest.approx(want, abs=0.002)
    assert eased[125] == pytest.approx(1 + 1 + 0.375, abs=0.002), "the tail starts exactly where the curve ends"
    # Inside the ramp the frame spacing glides from 1× (40 ms) down to 4× (10 ms) and back.
    gaps = [round(b - a, 3) for a, b in zip(eased, eased[1:])]
    ramp = gaps[25:125]  # frames 25..125: the ramp (1.00–4.96 s) and its join into the 1× tail
    assert ramp[0] > 0.03 and min(ramp) <= 0.011 and ramp[-1] > 0.03
    assert max(abs(b - a) for a, b in zip(ramp, ramp[1:])) < 0.012, "no lurch between neighbouring frames"
    assert ramp[-1] > 0.035, "and no short frame at the join"
    # And the shipped mp4 lasts what the curve says.
    source = render.probe(src)
    mp4 = render.render_output(src, tmp_path / "out", spec, marks=marks, source=source)
    assert mp4["duration_s"] == pytest.approx(want, abs=0.1) and mp4["violations"] == []


@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
@pytest.mark.parametrize(
    "factor, tail, container",
    [(0.25, 7.5, "webm"), (4.0, 1.875, "webm"), (0.25, 7.5, "ts"), (4.0, 1.875, "ts")],
)
def test_real_eased_ramp_tail_starts_on_the_exact_boundary(tmp_path, factor, tail, container):
    # Review repro (ffmpeg 8.0.1, 25 fps, ramp 1–3 s, ease 0.5): concat sized the ramp's last
    # frame as if flat, so the tail started at 7.591 / 1.852 s instead of 7.500 / 1.875 s.
    import shutil

    # T in setpts is the frame time in SECONDS whatever the stream's timebase (ffmpeg-filters:
    # "T  the time in seconds of the current frame"); the remap divides by TB once, at the end.
    # So the same boundary holds on a 1/1000 webm and a 1/90000 MPEG-TS.
    ff = shutil.which("ffmpeg")
    src = tmp_path / f"take.{container}"
    codec = ["-c:v", "libvpx-vp9", "-b:v", "100k"] if container == "webm" else ["-c:v", "libx264", "-f", "mpegts"]
    subprocess.run(
        [ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=160x100:rate=25", "-t", "4",
         *codec, str(src)],
        check=True,
    )  # fmt: skip
    tb = subprocess.run(
        [shutil.which("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=time_base",
         "-of", "csv=p=0", str(src)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert set(tb.split()) == {"1/1000" if container == "webm" else "1/90000"}
    segs = render.segments(0.0, 4.0, [(1.0, 3.0, factor)], [0.5])
    assert render.timeline_time(segs, 3.0) == pytest.approx(tail)
    times = _frame_times(ff, src, render.timeline_filter(segs, None, None))
    assert len(times) == 100 and all(b > a for a, b in zip(times, times[1:]))
    assert times[75] == pytest.approx(tail, abs=0.002), "frame at source 3.00 s opens the tail on the boundary"
    assert times[-1] == pytest.approx(tail + 0.96, abs=0.002)


@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
def test_real_multiple_eased_ramps_do_not_compound_drift(tmp_path, monkeypatch):
    import shutil

    ff = shutil.which("ffmpeg")
    monkeypatch.setattr(deps, "ffmpeg", lambda: ff)
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))
    src = tmp_path / "take.webm"
    subprocess.run(
        [ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=160x100:rate=25", "-t", "10",
         "-c:v", "libvpx-vp9", "-b:v", "100k", str(src)],
        check=True,
    )  # fmt: skip
    marks = {}
    spec = render.normalize_output(
        {"name": "m", "format": "mp4", "start": 0.5, "end": 9.0, "speed": [
            {"from": 1, "to": 3, "factor": 4, "ease": 0.5},
            {"from": 4, "to": 6, "factor": 0.5, "ease": 0.4},
            {"from": 7, "to": 8.5, "factor": 3, "ease": True}]}, marks, 10.0,
    )  # fmt: skip
    segs = render.segments(spec["start"], spec["end"], spec["ramps"], spec["eases"])
    times = _frame_times(ff, src, render.timeline_filter(segs, None, None))
    assert len(times) == 212 and all(b > a for a, b in zip(times, times[1:]))
    for i, ts in enumerate(times):  # every frame where the curve puts it — boundaries included
        assert ts == pytest.approx(render.timeline_time(segs, 0.52 + i * 0.04), abs=0.002)
    mp4 = render.render_output(src, tmp_path / "o", spec, marks=marks, source=render.probe(src))
    assert mp4["duration_s"] == pytest.approx(render.timeline_duration(segs), abs=1 / 30 + 0.01)


# ── hardening (v0.1.1) ─────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "bad, match",
    [
        ({"width": 100_000}, "width 100000 is outside"),
        ({"width": -4}, "width -4 is outside"),
        ({"fps": 10_000}, "fps 10000 is outside"),
        ({"fps": "nan"}, "fps nan is outside"),
        ({"crf": 99}, "crf 99 is outside"),
        ({"start": "nan"}, "isn't a usable time"),
        ({"end": "inf"}, "isn't a usable time"),
        ({"start": -3}, "isn't a usable time"),
        ({"speed": [{"from": 1, "to": 2, "factor": "nan"}]}, "outside 0.25..32"),
        ({"crop": {"x": -1, "y": 0, "width": 100, "height": 100}}, "crop must be inside"),
        ({"crop": {"x": 0, "y": 0, "width": 0, "height": 100}}, "crop must be inside"),
        ({"max_bytes": 5}, "max_bytes 5 is outside"),
    ],
)
def test_specs_are_bounded(bad, match):
    with pytest.raises(render.RenderError, match=match):
        _spec(**bad)


def test_an_ffmpeg_timeout_is_a_render_error_not_a_crash(tmp_path):
    def runner(cmd):
        raise subprocess.TimeoutExpired(cmd, render.FFMPEG_TIMEOUT_S)

    with pytest.raises(render.RenderError, match="ran past its 600s limit"):
        render.render_output("/x.webm", tmp_path, _spec(), marks=MARKS, source={"width": 1280}, runner=runner)
    with pytest.raises(render.RenderError, match="ran past"):
        render.probe("/x.webm", runner=runner)


def test_unreadable_ffprobe_output_is_a_render_error():
    def runner(cmd):
        return subprocess.CompletedProcess(cmd, 0, "not json", "")

    with pytest.raises(render.RenderError, match="unreadable"):
        render.probe("/x.webm", runner=runner)


def test_the_size_ladder_stops_at_its_time_budget(tmp_path, monkeypatch):
    clock = iter([0.0] + [render.OUTPUT_BUDGET_S + 1.0] * 50)
    monkeypatch.setattr(render.time, "monotonic", lambda: next(clock))
    ff = FakeFF(sizes=[50_000_000] * 20)
    r = render.render_output(
        "/x.webm", tmp_path, _spec(limit="github_attachment_video_free"), marks=MARKS, source={"width": 1280}, runner=ff
    )
    assert len(r["attempts"]) == 1 and "render budget" in r["violations"][0]


def test_the_shot_scripting_worked_example_is_a_valid_script_and_a_continuous_render():
    """The skill's example is copied by agents — it must validate as written."""
    skill = (Path(render.__file__).parent / "skills" / "shot-scripting" / "SKILL.md").read_text()
    blocks = re.findall(r"```yaml\n(.*?)```", skill, re.S)
    script = shotscript.validate(next(b for b in blocks if "base_url:" in b and "steps:" in b))
    ops = [st["op"] for st in script["steps"]]
    marks = [st["name"] for st in script["steps"] if st["op"] == "mark"]
    assert ops.index("click") < ops.index("type"), "the result's view is opened BEFORE the action"
    assert script["steps"][-1]["op"] == "mark" and ops[-3] == "hold", "ends held on the result"
    out = yaml.safe_load(next(b for b in blocks if "outputs:" in b))["outputs"][0]
    spec = render.normalize_output(out, {m: float(i) for i, m in enumerate(marks)}, 99.0)
    assert spec["continuous"] and all(f <= render.MAX_CONTINUOUS_FACTOR for _, _, f in spec["ramps"])
    assert spec["warnings"] == [] and all(spec["eases"]), "the example's ramps are eased"


# ── deliverable quality (Josh 10-15: 2K, crisp smallest text) ──────────────────────────


def test_deliverable_mp4_defaults_to_crf_16_preset_slow():
    assert render.DELIVERABLE_CRF <= 17 and render.QUALITY_FLOOR_CRF == 20
    s = _spec()
    assert s["crf"] == render.DELIVERABLE_CRF == 16
    joined = " ".join(render.mp4_cmd("ffmpeg", "in.webm", "out.mp4", "[0:v]null[base]", crf=s["crf"], fps=30))
    for flag in ("-c:v libx264", "-preset slow", "-crf 16", "-pix_fmt yuv420p", "-movflags +faststart"):
        assert flag in joined
    assert _spec(crf=26)["crf"] == 26, "an explicit crf is the caller choosing a smaller file"


def test_a_bare_max_bytes_never_degrades_past_crf_20_and_warns_instead(tmp_path):
    ff = FakeFF(sizes=[30_000_000, 25_000_000, 20_000_000, 15_000_000])
    r = render.render_output(
        "in.webm", tmp_path, _spec(max_bytes=8_000_000), marks=MARKS, source={"width": 2560}, runner=ff
    )
    assert [(a["crf"], a["width"]) for a in r["attempts"]] == [(16, 2560), (20, 2560)], "CRF only, full width, ≤ 20"
    assert r["violations"] == [], "a bare max_bytes is a wish, not a hard limit"
    assert any("kept deliverable quality" in w for w in r["warnings"]), r["warnings"]
    assert render.mp4_ladder(16, None, 2560, degrade=False) == [(16, 2560), (20, 2560)]
    assert render.mp4_ladder(24, None, 2560, degrade=False) == [(24, 2560)]


def test_a_bare_max_bytes_that_fits_is_silent(tmp_path):
    ff = FakeFF(sizes=[5_000_000])
    r = render.render_output(
        "in.webm", tmp_path, _spec(max_bytes=8_000_000), marks=MARKS, source={"width": 2560}, runner=ff
    )
    assert [a["crf"] for a in r["attempts"]] == [16] and r["warnings"] == [] and r["violations"] == []


def test_a_platform_limit_may_degrade_but_says_so_and_a_tighter_bare_max_bytes_does_not(tmp_path):
    # fits the 10 MB platform cap at crf 20, but not the tighter bare 5 MB → stops at crf 20
    ff = FakeFF(sizes=[12_000_000, 9_000_000, 4_000_000])
    s = _spec(limit="github_attachment_video_free", max_bytes=5_000_000)
    r = render.render_output("in.webm", tmp_path, s, marks=MARKS, source={"width": 2560}, runner=ff)
    assert [a["crf"] for a in r["attempts"]] == [16, 20]
    assert r["violations"] == [] and any("kept deliverable quality" in w for w in r["warnings"])

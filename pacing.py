"""Pacing — what a clip's file and captions measure against the viral-clip-craft defaults.

Reads the video through ffmpeg (a frame-difference pass) and the asset's recorded captions.
It reports numbers and a pass/warn per rule. The thresholds are starting defaults, not facts:
only the reading speed comes from a published standard (Netflix's 20 characters a second), the
rest are vendor-grade guidance. A warn is something to look at, and it can be right to keep one,
such as a held frame while a reply is read. Measurement never fails a render: if ffmpeg can't
read the file, the report says it wasn't measured.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from . import deps, render

SAMPLE_FPS = 10
CHANGE_LEVEL = 40.0  # a sampled frame "changed" if some pixel moved this far (0-255); skips encoder noise
EVENT_GAP_S = 0.3  # changes closer than this are one event

MAX_FIRST_ACTION_S = 3.0
MAX_QUIET_S = 5.0
MAX_CADENCE_S = 5.0
MAX_CPS = 20.0
MIN_CAPTION_S = 1.0
LENGTH_S = (15.0, 30.0)
MAX_BOOKEND_SHARE = 0.15

# Length budgets per channel (seconds, warn outside). Vendor-grade guidance and Cinetic Studio's
# defaults (16-22 s for one feature, 22-32 s for a launch), not facts. ``teaser`` is a render's
# default, ``launch`` a montage's.
CHANNELS: dict[str, tuple[float, float]] = {
    "teaser": LENGTH_S,
    "readme_hero": (8.0, 20.0),
    "x": (15.0, 45.0),
    "linkedin": (15.0, 60.0),
    "shorts": (15.0, 60.0),
    "launch": (20.0, 60.0),  # the montage-editing skill's 6-9 beats in 45-60 s fit
    "walkthrough": (30.0, 180.0),
}
DEFAULT_CHANNEL = "teaser"

# HOLD thresholds (#67): far past the warn defaults, so a clip that crosses one is a clip an operator
# rejects as boring (the 2026-11 audit: 46-247 s deliverables, one caption up for 116 s). A held clip
# stays `rendered` until it's fixed or kept on purpose with a reason (keep_pacing on
# campaign_asset_update).
HOLD_QUIET_S = 10.0
HOLD_CAPTION_S = 10.0
HOLD_FIRST_ACTION_S = 6.0
HOLD_BOOKEND_SHARE = 0.4
HOLD_LENGTH_FACTOR = 2.0  # × the channel's longest

# Cinetic Studio's tempo review (MIT): the stretch with the least picture moving, set against the
# one with the most, so the editor watches the weak seconds beside the strong ones.
WINDOW_S = 2.0

DEFAULTS_NOTE = "Thresholds are starting defaults, not facts; judge a warn by watching the clip."

_YMAX = re.compile(r"lavfi\.signalstats\.YMAX=([0-9.]+)")
_YAVG = re.compile(r"lavfi\.signalstats\.YAVG=([0-9.]+)")


def _samples(path: str, runner: Any = None) -> list[tuple[float, float]] | None:
    """``[(t, share of the frame that changed)]`` at ``SAMPLE_FPS``, or None. A pixel "changed" if
    it moved at least ``CHANGE_LEVEL`` from the sample before: the difference is thresholded to
    0/255, so YMAX says whether anything changed and YAVG/255 how much of the frame did."""
    ff = deps.ffmpeg()
    if not ff:
        return None
    cmd = [
        ff, "-hide_banner", "-loglevel", "error", "-nostats", "-i", path, "-an", "-vf",
        f"fps={SAMPLE_FPS},scale=640:-2,format=gray,tblend=all_mode=difference,"
        f"lut=y='if(gte(val,{CHANGE_LEVEL:g}),255,0)',signalstats,"
        "metadata=print:key=lavfi.signalstats.YMAX:file=-,metadata=print:key=lavfi.signalstats.YAVG:file=-",
        "-f", "null", "-",
    ]  # fmt: skip
    try:
        res = (runner or _run)(cmd)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    out = res.stdout or ""
    peaks = [float(v) for v in _YMAX.findall(out)]
    if not peaks:
        return None
    areas = [float(v) / 255 for v in _YAVG.findall(out)]
    if len(areas) != len(peaks):
        areas = [1.0 if p >= CHANGE_LEVEL else 0.0 for p in peaks]
    return [
        (round((i + 1) / SAMPLE_FPS, 2), a if p >= CHANGE_LEVEL else 0.0) for i, (p, a) in enumerate(zip(peaks, areas))
    ]


def _changed_times(path: str, runner: Any = None) -> list[float] | None:
    """Times (s) of sampled frames that differ visibly from the frame before, or None."""
    samples = _samples(path, runner)
    if samples is None:
        return None
    return [t for t, area in samples if area > 0]


def windows(samples: list[tuple[float, float]], end: float, window_s: float = WINDOW_S) -> dict[str, Any] | None:
    """The weakest and strongest ``window_s`` stretch before ``end`` by the mean share of the frame
    that changed: ``{weakest: {start, end, moving}, strongest: {…}}`` (moving is 0..1), or None
    when the clip is shorter than two windows."""
    pts = [(t, a) for t, a in samples if t <= end]
    per = max(1, int(round(window_s * SAMPLE_FPS)))
    if end < 2 * window_s or len(pts) < 2 * per:
        return None
    scored = []
    for i in range(0, len(pts) - per + 1):
        chunk = pts[i : i + per]
        scored.append((sum(a for _, a in chunk) / per, chunk[0][0] - 1 / SAMPLE_FPS, chunk[-1][0]))

    def row(x: tuple[float, float, float]) -> dict[str, float]:
        return {"start": round(max(0.0, x[1]), 1), "end": round(x[2], 1), "moving": round(x[0], 4)}

    return {"weakest": row(min(scored)), "strongest": row(max(scored)), "window_s": window_s}


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=render.FFMPEG_TIMEOUT_S
    )


def events(changed: list[float]) -> list[float]:
    """Each run of changes as one event, at the time it starts."""
    out: list[float] = []
    prev = None
    for t in changed:
        if prev is None or t - prev > EVENT_GAP_S:
            out.append(t)
        prev = t
    return out


def quiet_spans(changed: list[float], duration: float) -> tuple[float, float, float]:
    """(seconds, from, to) of the longest stretch with no visible change, ends included."""
    best = (0.0, 0.0, 0.0)
    for a, b in zip([0.0, *changed], [*changed, duration]):
        if b - a > best[0]:
            best = (round(b - a, 2), a, b)
    return best


def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def rules(
    *,
    duration: float,
    total: float | None = None,
    changed: list[float] | None,
    captions: list[dict[str, Any]],
    bookend_share: float,
    bookends: str,
    channel: str = DEFAULT_CHANNEL,
) -> list[dict[str, Any]]:
    """Each rule as {rule, status: pass|warn|unmeasured, value, detail}. ``duration`` is the clip
    the changes were measured on; ``total`` the whole file with its bookends (default: the same)."""
    total = duration if total is None else total
    lo, hi = CHANNELS.get(channel, LENGTH_S)
    out: list[dict[str, Any]] = []

    def add(rule: str, ok: bool | None, value: str, detail: str = "") -> None:
        status = "unmeasured" if ok is None else ("pass" if ok else "warn")
        out.append({"rule": rule, "status": status, "value": value, "detail": detail})

    if changed is None:
        add("first action", None, "not measured", "ffmpeg couldn't read the frames")
        add("longest quiet span", None, "not measured")
        add("change cadence", None, "not measured")
    else:
        first = changed[0] if changed else None
        opens_on_logo = bookends == "brand"
        add(
            "first action",
            first is not None and first <= MAX_FIRST_ACTION_S and not opens_on_logo,
            "none" if first is None else f"{first:.1f}s",
            "opens on the brand intro: use bookends: short" if opens_on_logo else f"want ≤ {MAX_FIRST_ACTION_S:g}s",
        )
        quiet, a, b = quiet_spans(changed, duration)
        add(
            "longest quiet span",
            quiet <= MAX_QUIET_S,
            f"{quiet:.1f}s",
            f"at {a:.1f}–{b:.1f}s; want ≤ {MAX_QUIET_S:g}s, unless it's a deliberate reading hold",
        )
        ev = events(changed)
        gaps = [round(q - p, 2) for p, q in zip(ev, ev[1:])]
        cadence = _median(gaps) if gaps else duration
        add("change cadence", cadence <= MAX_CADENCE_S, f"{cadence:.1f}s median", f"want ≤ {MAX_CADENCE_S:g}s")
    for i, c in enumerate(captions, 1):
        s, e = c.get("out_start"), c.get("out_end")
        if s is None or e is None or e <= s:
            continue
        secs = e - s
        cps = len(str(c.get("text") or "")) / secs
        add(
            f"caption {i}",
            cps <= MAX_CPS and secs >= MIN_CAPTION_S,
            f"{secs:.1f}s, {cps:.0f} chars/s",
            f"{str(c.get('text'))[:40]!r}; want ≤ {MAX_CPS:g} chars/s",
        )
    add("bookend share", bookend_share <= MAX_BOOKEND_SHARE, f"{bookend_share:.0%}", f"want ≤ {MAX_BOOKEND_SHARE:.0%}")
    add(
        "length",
        lo <= total <= hi,
        f"{total:.1f}s",
        f"{'a' if channel != 'x' else 'an'} {channel.replace('_', ' ')} wants {lo:g}–{hi:g}s",
    )
    return out


def holds(
    *,
    duration: float,
    total: float,
    changed: list[float] | None,
    captions: list[dict[str, Any]],
    bookend_share: float,
    bookends: str,
    channel: str = DEFAULT_CHANNEL,
) -> list[str]:
    """Why a clip is HELD from review, each naming its measurement ([] = not held). Only what was
    measured can hold a clip."""
    out: list[str] = []
    if changed is not None:
        first = changed[0] if changed else None
        # A whole clip with nothing changing holds only when it's longer than the threshold itself.
        late = first > HOLD_FIRST_ACTION_S if first is not None else duration > HOLD_FIRST_ACTION_S
        if bookends != "brand" and late:
            out.append(
                "nothing visibly changes in the first "
                + (f"{first:.1f}s" if first is not None else f"{duration:.1f}s (the whole clip)")
                + f" (hold past {HOLD_FIRST_ACTION_S:g}s)"
            )
        quiet, a, b = quiet_spans(changed, duration)
        if quiet > HOLD_QUIET_S:
            out.append(f"{quiet:.1f}s with no visible change at {a:.1f}–{b:.1f}s (hold past {HOLD_QUIET_S:g}s)")
    for i, c in enumerate(captions, 1):
        s, e = c.get("out_start"), c.get("out_end")
        if s is not None and e is not None and e - s > HOLD_CAPTION_S:
            out.append(f"caption {i} stays up {e - s:.1f}s (hold past {HOLD_CAPTION_S:g}s)")
    if bookend_share > HOLD_BOOKEND_SHARE:
        out.append(f"the bookends are {bookend_share:.0%} of the runtime (hold past {HOLD_BOOKEND_SHARE:.0%})")
    _lo, hi = CHANNELS.get(channel, LENGTH_S)
    if total > hi * HOLD_LENGTH_FACTOR:
        out.append(
            f"{total:.1f}s long for a {channel.replace('_', ' ')} (budget {hi:g}s, hold past {hi * HOLD_LENGTH_FACTOR:g}s"
            " — name a longer channel if this really is a walkthrough)"
        )
    return out


def script(captions: list[dict[str, Any]]) -> list[str]:
    """The captions alone, in the order a viewer reads them, with their windows (Cinetic Studio's
    "play the words before there is a movie"): could someone explain the product from these words?"""
    rows = sorted(
        (c for c in captions if c.get("out_start") is not None and c.get("out_end") is not None),
        key=lambda c: c["out_start"],
    )
    return [f"{c['out_start']:.1f}–{c['out_end']:.1f}s  {c.get('text')}" for c in rows]


def measure_asset(asset: dict[str, Any], runner: Any = None) -> dict[str, Any]:
    """The report for one clip asset: its rules, measured from the file it points at."""
    meta = asset.get("meta") or {}
    path = str(asset.get("path") or "")
    duration = float(asset.get("duration_s") or 0.0)
    if not duration:
        try:
            duration = float(render.probe(path).get("duration_s") or 0.0)
        except (render.RenderError, OSError):
            duration = 0.0
    recipe = str(meta.get("bookends") or "")
    bookends = "short" if recipe.startswith("short") else ("brand" if recipe else "none")
    clip = str(meta.get("unbookended") or "")
    clip_s = 0.0
    if clip and Path(clip).is_file():
        try:
            clip_s = float(render.probe(clip).get("duration_s") or 0.0)
        except (render.RenderError, OSError):
            clip_s = 0.0
    share = max(0.0, 1 - clip_s / duration) if clip_s and duration else 0.0
    samples = _samples(clip if bookends != "none" and clip_s else path, runner)
    changed = None if samples is None else [t for t, area in samples if area > 0]
    channel = channel_of(asset)
    measured = clip_s or duration
    # A deliberate final hold (spec.hold) is a reading pause, not dead air: leave it out of the
    # quiet-span and weakest-window measurements.
    tail = _num((meta.get("spec") or {}).get("hold") if isinstance(meta.get("spec"), dict) else 0)
    body = max(0.0, measured - tail)
    captions = meta.get("caption_timing") or []
    kw = dict(captions=captions, bookend_share=share, bookends=bookends, channel=channel)
    return {
        "duration_s": duration,
        "bookends": bookends,
        "channel": channel,
        "rules": rules(duration=body, total=duration, changed=changed, **kw),
        "held": holds(duration=body, total=duration, changed=changed, **kw),
        "windows": windows(samples, body) if samples else None,
        "script": script(captions),
    }


def _num(v: Any) -> float:
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def channel_of(asset: dict[str, Any]) -> str:
    """The channel an asset is cut for: its render spec's or montage output's ``channel``, else the
    kind's default (a montage is a launch cut, anything else a teaser)."""
    meta = asset.get("meta") or {}
    for src in (meta.get("spec"), meta.get("output")):
        if isinstance(src, dict) and src.get("channel") in CHANNELS:
            return str(src["channel"])
    return "launch" if asset.get("kind") == "montage" else DEFAULT_CHANNEL


def window_text(w: dict[str, Any] | None) -> str:
    if not w:
        return ""
    weak, strong = w["weakest"], w["strongest"]
    return (
        f"weakest {w['window_s']:g}s: {weak['start']:.1f}–{weak['end']:.1f}s ({weak['moving']:.1%} of the frame "
        f"moving) vs strongest {strong['start']:.1f}–{strong['end']:.1f}s ({strong['moving']:.1%})"
    )


def report_text(report: dict[str, Any]) -> str:
    lines = [
        f"- {r['status'].upper()} {r['rule']}: {r['value']}" + (f" ({r['detail']})" if r["detail"] else "")
        for r in report["rules"]
    ]
    if report.get("windows"):
        lines.append(
            f"- {window_text(report['windows'])}. Watch the weakest beside the strongest at full speed: cut where "
            "the viewer has already understood the shot, or start the next action under it."
        )
    if report.get("held"):
        lines.append(
            "HELD from review — " + "; ".join(report["held"]) + ". Fix the cut, or keep it on purpose with "
            "campaign_asset_update(…, status='ready_for_review', keep_pacing='<why>')."
        )
    if report.get("script"):
        lines += [
            "Script (the captions alone, in order — could a viewer explain the product from these words?):",
            *(f"  {row}" for row in report["script"]),
        ]
    return "\n".join([*lines, DEFAULTS_NOTE])


def stored(report: dict[str, Any]) -> dict[str, Any]:
    """What an asset keeps as ``meta.pacing``."""
    return {k: report.get(k) for k in ("channel", "rules", "held", "windows", "script")}


def summary_from(report: dict[str, Any]) -> str:
    """One line for a render reply, from a measured report."""
    warns = [r for r in report["rules"] if r["status"] == "warn"]
    if all(r["status"] == "unmeasured" for r in report["rules"][:3]):
        return "pacing: not measured"
    head = f"pacing: {len(report['rules']) - len(warns)}/{len(report['rules'])} defaults met"
    line = head + (f"; warn: {', '.join(r['rule'] + ' ' + r['value'] for r in warns[:3])}" if warns else "")
    if report.get("windows"):
        line += f"; {window_text(report['windows'])}"
    if report.get("held"):
        line += "\n    ⚠ HELD from review: " + "; ".join(report["held"])
    return line


def summary_line(asset: dict[str, Any]) -> str:
    """Measure an asset and return its one-line summary. Never raises."""
    try:
        return summary_from(measure_asset(asset))
    except Exception as e:  # noqa: BLE001 — a measurement never fails a render
        return f"pacing: not measured ({e})"

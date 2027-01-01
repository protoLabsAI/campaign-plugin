"""Must-haves: the short list of things an asset has to be, held to before the operator sees it (#79).

Each line is one thing that can be seen to be so or not. Lines this module can read on its own (a
pixel size, a shape, a length, a frame rate, a quoted caption) are checked against the file's recorded
facts. Every other line needs the agent to say where in the file it can be seen. An answer belongs to
one file: attach or render another and it has to be answered again.

Host-free and pure: rows in, problems out. ``store`` applies it to the agent's move to
``ready_for_review``; the operator's approval is never held by it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

MAX_LINES = 12
MAX_CHARS = 200
MIN_ANSWER = 8  # "yes" and "done" say nothing about where to look
ANSWERS = "must_have_answers"  # the meta key

EXACT_S = 0.5  # how far off a stated length may be
ABOUT = 0.15  # "about 20 seconds": either way
SHAPE = 0.02  # "9:16": relative, so an encoder's even-pixel rounding passes

_NUM = r"(\d+(?:\.\d+)?)"
_UNIT = r"(?:s|secs?|seconds?)"
_SIZE = re.compile(r"(\d{2,5})\s*[x×]\s*(\d{2,5})(?:\s*(?:px|pixels))?", re.I)
_SHAPE = re.compile(r"(\d{1,2}):(\d{1,2})(?:\s+(?:aspect(?: ratio)?|landscape|portrait|vertical))?", re.I)
_FPS = re.compile(_NUM + r"\s*(?:fps|frames (?:a|per) second)", re.I)
_RANGE = re.compile(rf"(?:between\s+)?{_NUM}\s*{_UNIT}?\s*(?:-|–|to|and)\s*{_NUM}\s*{_UNIT}(?:\s+long)?", re.I)
_LENGTH = re.compile(
    r"(?:(?P<about>about|around|roughly)\s+|(?P<max>under|up to|at most|no more than|no longer than|max)\s+"
    rf"|(?P<min>over|at least|no less than|min)\s+|exactly\s+)?(?P<n>\d+(?:\.\d+)?)\s*{_UNIT}(?:\s+long)?",
    re.I,
)
_QUOTED = re.compile(r"[\"“]([^\"“”]+)[\"”]")


def clean(value: Any) -> list[str]:
    """The list as stored. Takes a list, a JSON list, or text with one line each; raises ValueError."""
    if value in (None, ""):
        return []
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                value = json.loads(text)
            except json.JSONDecodeError as e:
                raise ValueError(f"must_have isn't valid JSON: {e}") from None
        else:
            value = text.splitlines()
    if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
        raise ValueError("must_have is a list of short lines of text")
    lines = [re.sub(r"^\s*[-*•]\s+", "", " ".join(x.split())).strip() for x in value]
    lines = list(dict.fromkeys(x for x in lines if x))
    if len(lines) > MAX_LINES:
        raise ValueError(f"{len(lines)} must-haves is too many: keep the {MAX_LINES} that matter")
    for x in lines:
        if len(x) > MAX_CHARS:
            raise ValueError(f"a must-have is one short line (at most {MAX_CHARS} characters): {x[:60]!r}…")
    return lines


def _bare(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.lower().replace("’", "'")))


def _length(line: str, is_s: float) -> bool | None:
    if m := _RANGE.fullmatch(line):
        low, high = sorted((float(m[1]), float(m[2])))
        return low - EXACT_S <= is_s <= high + EXACT_S
    if not (m := _LENGTH.fullmatch(line)):
        return None
    want = float(m["n"])
    if m["max"]:
        return is_s <= want + 0.05
    if m["min"]:
        return is_s >= want - 0.05
    return abs(is_s - want) <= (max(EXACT_S, want * ABOUT) if m["about"] else EXACT_S)


def measure(line: str, asset: dict[str, Any]) -> tuple[bool, str] | None:
    """``(met, what the file is)`` when the whole line is something the recorded facts settle, else
    None: it needs an answer. A line that says more than one thing is never half-checked."""
    text = line.strip().rstrip(".")
    meta = asset.get("meta") or {}
    w, h = int(asset.get("width") or 0), int(asset.get("height") or 0)
    if w and h:
        if m := _SIZE.fullmatch(text):
            return (w, h) == (int(m[1]), int(m[2])), f"{w}×{h}"
        if (m := _SHAPE.fullmatch(text)) and int(m[1]) and int(m[2]):
            want = int(m[1]) / int(m[2])
            return abs(w / h / want - 1) <= SHAPE, f"{w}×{h}"
    dur = float(asset.get("duration_s") or 0)
    if dur and (met := _length(text, dur)) is not None:
        return met, f"{dur:.1f} s"
    fps = (meta.get("master") or {}).get("fps")
    if fps and (m := _FPS.fullmatch(text)):
        return abs(float(fps) - float(m[1])) < 0.05, f"{float(fps):g} fps"
    if m := _QUOTED.fullmatch(text):
        # Only a caption we burned in is known here. Words missing from the captions may still be in
        # the footage, so that asks for an answer and is never a failure.
        said = f" {_bare(m[1])} "
        for c in meta.get("caption_timing") or []:
            if said.strip() and said in f" {_bare(str(c.get('text') or ''))} ":
                return True, f"caption at {float(c.get('out_start') or 0):.1f} s"
    return None


def _file_key(asset: dict[str, Any]) -> list[Any]:
    # by name, not folder: a copy in another collection is still the file that was looked at
    return [Path(str(asset.get("path") or "")).name, int(asset.get("size_bytes") or 0)]


def answers(asset: dict[str, Any]) -> dict[str, str]:
    """What was answered about THIS file: answers given about another file don't count."""
    kept = (asset.get("meta") or {}).get(ANSWERS) or {}
    return dict(kept.get("lines") or {}) if kept.get("file") == _file_key(asset) else {}


def answer(lines: list[str], asset: dict[str, Any], given: Any) -> dict[str, Any]:
    """The asset's meta with ``given`` ({line number or the line: where it can be seen}) added."""
    if not isinstance(given, dict) or not given:
        raise ValueError("must_have_answers maps a line's number to where it can be seen: {2: 'at 0:11, top right'}")
    if not lines:
        raise ValueError("this asset has no must-haves to answer")
    if not asset.get("path"):
        raise ValueError("there is no file yet: must-haves are answered about the finished file")
    now = answers(asset)
    for key, where in given.items():
        k = str(key).strip()
        line = lines[int(k) - 1] if k.isdigit() and 1 <= int(k) <= len(lines) else k if k in lines else None
        if line is None:
            raise ValueError(f"no must-have {k!r}: there are {len(lines)}, numbered from 1")
        if (found := measure(line, asset)) is not None:
            if not found[0]:
                raise ValueError(f"must-have {k} ({line}) is measured, not answered: the file is {found[1]}")
            continue
        said = " ".join(str(where or "").split())
        if len(said) < MIN_ANSWER:
            raise ValueError(f"must-have {k} needs where it can be seen (a time, a place in the frame), not {said!r}")
        now[line] = said[:300]
    return {**(asset.get("meta") or {}), ANSWERS: {"file": _file_key(asset), "lines": now}}


def standing(lines: list[str], asset: dict[str, Any]) -> list[dict[str, Any]]:
    """Each line with where it stands: ``met``, ``unmet`` or ``unanswered``, and what says so."""
    said = answers(asset)
    out = []
    for n, line in enumerate(lines, 1):
        found = measure(line, asset)
        if found is not None:
            state, why = ("met" if found[0] else "unmet"), found[1]
        else:
            state, why = ("met", said[line]) if line in said else ("unanswered", "")
        out.append({"n": n, "line": line, "state": state, "why": why})
    return out


def problems(lines: list[str], asset: dict[str, Any]) -> list[str]:
    """Why its must-haves keep it from review ([] = they don't)."""
    rows = standing(lines, asset)
    out = [f"must-have {r['n']} ({r['line']}) isn't so: the file is {r['why']}" for r in rows if r["state"] == "unmet"]
    if todo := [r for r in rows if r["state"] == "unanswered"]:
        out.append(
            "look at the file and say where each of these can be seen, with must_have_answers={number: 'where'}: "
            + ", ".join(f"{r['n']}. {r['line']}" for r in todo)
        )
    return out


def report(lines: list[str], asset: dict[str, Any]) -> list[str]:
    """One line each, for ``campaign_asset``."""
    if not asset.get("path"):
        return [f"{n}. {x}" for n, x in enumerate(lines, 1)]
    mark = {"met": "✓", "unmet": "✗", "unanswered": "?"}
    return [
        f"{r['n']}. {mark[r['state']]} {r['line']}" + (f" ({r['why']})" if r["why"] else " (not answered yet)")
        for r in standing(lines, asset)
    ]

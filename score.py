"""Score — licensed music beds under renders and montages (#19).

Three parts:

* **The catalog** (``audio/catalog.json``): 70 music selections and 57 sound-effect sources with
  their licence (CC0, CC BY, public domain), source page, credit template, tags and an editing
  idea. Taken verbatim from Cinetic Studio (https://github.com/Leonxlnx/cinetic, MIT, see
  ``audio/NOTICE.md``). It holds links, not audio: :func:`suggest` searches it offline.
* **The library** (``<data dir>/audio/library.json`` + the files beside it): every bed a render
  may use, each with its title, artist, licence, licence link, source page, public credit and the
  file's SHA-256. Nothing plays under a clip unless it's in the library, and nothing enters the
  library without a licence. :func:`add` copies in a local file (the agent downloads it with its
  own browser tools; this plugin makes no outbound calls of its own). A catalog title fills in the
  licence, credit and source by itself.
* **The mix** (:func:`mix`): the bed is trimmed (or looped) to the picture, faded in and out,
  loudness-normalised in two passes to ``TARGET_LUFS`` integrated under ``TARGET_TP`` true peak,
  offset by ``gain_db``, and muxed as AAC 48 kHz stereo without re-encoding the picture. The
  result is measured from the file (EBU R128) and the credit is returned so it lands on the asset.

Ducking under a voiceover waits for the voiceover (#20).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from . import deps, paths

Runner = Callable[[list[str]], subprocess.CompletedProcess]

CATALOG_PATH = Path(__file__).resolve().parent / "audio" / "catalog.json"
TARGET_LUFS = -14.0  # web/social integrated loudness
TARGET_TP = -1.5  # true peak before the AAC encode; the check wants ≤ -1 dBTP after it
TARGET_LRA = 11.0
AUDIO_BITRATE = 160_000  # bits/s, AAC stereo — counts toward a size budget
FFMPEG_TIMEOUT_S = 600
AUDIO_KEYS = ("bed", "gain_db", "fade_in_ms", "fade_out_ms", "start_s")
DEFAULT_FADE_IN_MS = 300
DEFAULT_FADE_OUT_MS = 1500
GAIN_DB = (-30.0, 6.0)
AUDIO_EXTS = (".mp3", ".wav", ".flac", ".ogg", ".oga", ".m4a", ".aac", ".opus")
# Licences a bed may carry. A licence outside these needs ``terms_checked`` — a sentence saying who
# checked the terms for this use — so a paid or bespoke licence is possible, never silent. NC
# (non-commercial) and ND (no derivatives) Creative Commons licences are NOT open here: a launch
# clip is commercial, and trimming, looping and mixing a track is a derivative.
OPEN_LICENSES = ("cc0", "cc by", "public domain", "original recording")
_RESTRICTED = re.compile(r"\b(nc|nd|non-?commercial|no-?deriv\w*)\b", re.I)


def is_open_license(license: str) -> bool:  # noqa: A002
    lic = (license or "").casefold()
    return any(k in lic for k in OPEN_LICENSES) and not _RESTRICTED.search(lic)


class ScoreError(ValueError):
    pass


# ── the catalog ──────────────────────────────────────────────────────────────
def catalog() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def _entry(title: str, item: dict[str, Any], rights: dict[str, Any], kind: str) -> dict[str, Any]:
    artist = item.get("artist") or rights.get("artist") or ""
    credit = item.get("credit") or rights.get("credit") or ""
    return {
        "kind": kind,
        "title": title,
        "artist": artist,
        "license": rights.get("license", ""),
        "license_url": rights.get("link", ""),
        "terms": item.get("terms") or rights.get("terms") or "",
        "source": item.get("source", ""),
        "alternate": item.get("alternate", ""),
        "tags": item.get("tags", ""),
        "idea": item.get("idea", ""),
        "credit": credit.format(title=title) if credit else "",
        "count": item.get("count"),
    }


def catalog_entries(kind: str = "music") -> list[dict[str, Any]]:
    data = catalog()
    if kind not in ("music", "fx"):
        raise ScoreError("kind must be music or fx")
    return [_entry(t, item, data["rights"].get(item["rights"], {}), kind) for t, item in data[kind].items()]


def find(title: str) -> dict[str, Any] | None:
    """The catalog entry with this title (case-insensitive), music first."""
    key = (title or "").strip().casefold()
    for kind in ("music", "fx"):
        for e in catalog_entries(kind):
            if e["title"].casefold() == key:
                return e
    return None


def _page(url: str) -> tuple[str, str, str, str]:
    """A source page's identity. The query and fragment count: incompetech lists every track at
    one path with its ISRC in the query, so host + path alone would make one booked track hide
    them all."""
    u = urlsplit(url or "")
    query = "&".join(sorted(q for q in u.query.split("&") if q and not q.lower().startswith("utm_")))
    return (u.hostname or "").lower().removeprefix("www."), u.path.rstrip("/"), query, u.fragment


def suggest(
    kind: str = "music",
    prefer: str = "",
    match: str = "",
    avoid: list[str] | tuple[str, ...] = (),
    used_sources: set[str] | None = None,
    limit: int = 4,
) -> tuple[list[dict[str, Any]], int]:
    """(candidates, how many were skipped as already used). ``match``: every word must appear in
    the title, artist, licence, tags or idea. ``prefer``: tags that rank a candidate higher. The
    shortlist then favours different artists and different instrumentation (Cinetic's rule)."""
    avoid_set = {a.strip().casefold() for a in avoid if a and a.strip()}
    used = {_page(u) for u in (used_sources or set()) if u}
    want = set(prefer.casefold().split())
    words = match.casefold().split()
    pool, skipped = [], 0
    for e in catalog_entries(kind):
        if e["title"].casefold() in avoid_set or e["artist"].casefold() in avoid_set:
            continue
        if used and any(_page(e[k]) in used for k in ("source", "alternate") if e[k]):
            skipped += 1
            continue
        hay = " ".join([e["title"], e["artist"], e["license"], e["tags"], e["idea"]]).casefold()
        if all(w in hay for w in words):
            pool.append(e)
    pool.sort(key=lambda e: -len(want & set(e["tags"].casefold().split())))
    chosen: list[dict[str, Any]] = []
    while pool and len(chosen) < max(1, int(limit)):

        def distance(e: dict[str, Any]) -> float:
            tags = set(e["tags"].casefold().split())
            score = 0.0
            for prior in chosen:
                used_tags = set(prior["tags"].casefold().split())
                score += (prior["artist"] == e["artist"]) + len(tags & used_tags) / max(1, len(tags | used_tags))
            fit = len(tags & want) / max(1, len(want))
            return score / max(1, len(chosen)) - fit

        pick = min(pool, key=distance)
        chosen.append(pick)
        pool.remove(pick)
    return chosen, skipped


# ── the library ──────────────────────────────────────────────────────────────
def library_dir() -> Path:
    d = paths.data_dir() / "audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _library_path() -> Path:
    return library_dir() / "library.json"


def library() -> dict[str, dict[str, Any]]:
    p = _library_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    tracks = data.get("tracks") if isinstance(data, dict) else None
    return tracks if isinstance(tracks, dict) else {}


def _save(tracks: dict[str, dict[str, Any]]) -> None:
    p = _library_path()
    tmp = p.with_name(f".{p.stem}.{uuid.uuid4().hex}.tmp")  # one per writer
    tmp.write_text(json.dumps({"schema": 1, "tracks": tracks}, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def get(track_id: str) -> dict[str, Any] | None:
    return library().get(str(track_id or "").strip())


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=FFMPEG_TIMEOUT_S
    )


def probe_audio(path: Path, runner: Runner | None = None) -> dict[str, Any]:
    fp = deps.ffprobe()
    if not fp:
        raise ScoreError("ffprobe isn't available — " + deps.ffmpeg_hint())
    res = (runner or _default_runner)(
        [fp, "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=codec_name,sample_rate,channels:format=duration", "-of", "json", str(path)]
    )  # fmt: skip
    try:
        data = json.loads(res.stdout or "{}")
    except ValueError:
        data = {}
    stream = (data.get("streams") or [None])[0]
    if not stream:
        raise ScoreError(f"{path.name} has no audio track")
    try:
        seconds = float((data.get("format") or {}).get("duration") or 0)
    except ValueError:
        seconds = 0.0
    if seconds <= 0:
        raise ScoreError(f"{path.name} has no readable running time")
    return {"codec": stream.get("codec_name"), "channels": stream.get("channels"), "duration_s": round(seconds, 2)}


def add(
    *,
    file: str = "",
    title: str = "",
    artist: str = "",
    license: str = "",  # noqa: A002 — the word the operator uses
    license_url: str = "",
    source: str = "",
    credit: str = "",
    tags: str = "",
    terms_checked: str = "",
    runner: Runner | None = None,
) -> dict[str, Any]:
    """Book a recording into the library and return its entry. A catalog title fills in the rest."""
    if not file:
        raise ScoreError("pass file: the recording saved locally (download it from its source page first)")
    known = find(title) if title else None
    if known:
        artist = artist or known["artist"]
        license = license or known["license"]
        license_url = license_url or known["license_url"]
        source = source or known["source"]
        credit = credit or known["credit"]
        tags = tags or known["tags"]
    if not title.strip():
        raise ScoreError("a bed needs a title")
    if not license.strip():
        raise ScoreError(
            f"no licence for {title!r}: give license (and license_url + source), or use a catalog title "
            "(campaign_score action=suggest). Unlicensed audio never goes under a clip"
        )
    lic = license.casefold()
    if not is_open_license(license) and not terms_checked.strip():
        raise ScoreError(
            f"{license!r} isn't an open licence for a launch clip (CC0, CC BY, public domain, original "
            "recording; NC and ND licences don't allow commercial use or edits): say who checked its terms "
            "for this use in terms_checked"
        )
    if "cc by" in lic and not (artist.strip() or credit.strip()):
        raise ScoreError("a CC BY recording needs its artist (or the exact credit line) so it can be attributed")
    if source and urlsplit(source).scheme not in ("https", "http"):
        raise ScoreError("source must be the public page the recording came from (an http(s) URL)")
    if not source and "original recording" not in lic:
        raise ScoreError("give source: the public page the recording came from, so the licence can be rechecked")
    d = library_dir()
    got = Path(file).expanduser()
    if not got.is_file():
        raise ScoreError(f"no file at {file}")
    if got.suffix.lower() not in AUDIO_EXTS:
        raise ScoreError(f"{got.name}: expected an audio file ({', '.join(AUDIO_EXTS)})")
    info = probe_audio(got, runner)
    sha = digest(got)
    track_id = paths.slug(title, "bed")
    tracks = library()
    if track_id in tracks and tracks[track_id].get("sha256") != sha:
        track_id = f"{track_id}-{sha[:6]}"
    dst = d / f"{track_id}{got.suffix.lower()}"
    if got.resolve() != dst.resolve():
        shutil.copyfile(got, dst)
    if not credit:
        credit = f"“{title}”" + (f" by {artist}" if artist else "") + f" — {license}"
    entry = {
        "id": track_id,
        "title": title.strip(),
        "artist": artist.strip(),
        "license": license.strip(),
        "license_url": license_url.strip(),
        "source": source.strip(),
        "credit": credit.strip(),
        "tags": tags.strip(),
        "terms_checked": terms_checked.strip(),
        "file": str(dst),
        "sha256": sha,
        **info,
        "from_catalog": bool(known),
    }
    tracks[track_id] = entry
    _save(tracks)
    return entry


def credit_lines(entries: list[dict[str, Any]]) -> list[str]:
    """The public credits for the beds used: credit, source page and licence link, once each."""
    out, seen = [], set()
    for e in entries:
        key = e.get("sha256") or e.get("id")
        if key in seen:
            continue
        seen.add(key)
        line = e.get("credit") or e.get("title") or ""
        extra = [x for x in (e.get("source"), e.get("license_url")) if x]
        out.append(line + (f" ({' · '.join(extra)})" if extra else ""))
    return out


# ── the mix ──────────────────────────────────────────────────────────────────
def normalize(value: Any, what: str = "audio") -> dict[str, Any] | None:
    """A render/montage ``audio`` spec → {bed, gain_db, fade_in_ms, fade_out_ms, start_s}. A bare
    string is the bed's library id. Raises :class:`ScoreError` naming the problem."""
    if value in (None, "", False):
        return None
    if isinstance(value, str):
        value = {"bed": value}
    if not isinstance(value, dict):
        raise ScoreError(f"{what} must be a library id or {{bed, gain_db, fade_in_ms, fade_out_ms, start_s}}")
    unknown = sorted(set(value) - set(AUDIO_KEYS))
    if unknown:
        raise ScoreError(f"{what}: unknown key(s) {', '.join(unknown)} — allowed: {', '.join(AUDIO_KEYS)}")
    bed = str(value.get("bed") or "").strip()
    if not bed:
        raise ScoreError(f"{what} needs bed: a library id (campaign_score action=list)")
    entry = get(bed)
    if entry is None:
        raise ScoreError(f"{what}: no bed {bed!r} in the library — book it first with campaign_score action=add")

    def num(key: str, default: float, lo: float, hi: float) -> float:
        raw = value.get(key)
        try:
            v = default if raw in (None, "") else float(raw)
        except (TypeError, ValueError):
            raise ScoreError(f"{what}.{key} must be a number") from None
        if not lo <= v <= hi:
            raise ScoreError(f"{what}.{key} {v:g} is outside {lo:g}..{hi:g}")
        return v

    return {
        "bed": bed,
        "gain_db": num("gain_db", 0.0, *GAIN_DB),
        "fade_in_ms": num("fade_in_ms", DEFAULT_FADE_IN_MS, 0, 10_000),
        "fade_out_ms": num("fade_out_ms", DEFAULT_FADE_OUT_MS, 0, 10_000),
        "start_s": num("start_s", 0.0, 0, max(0.0, float(entry.get("duration_s") or 0) - 0.5)),
    }


def reserve_bytes(seconds: float) -> int:
    """What the AAC track adds to a file of ``seconds`` (a size budget must leave room for it)."""
    return int(AUDIO_BITRATE * max(0.0, seconds) / 8 * 1.03) + 4096


def _chain(spec: dict[str, Any], dur: float) -> str:
    fi, fo = spec["fade_in_ms"] / 1000, min(spec["fade_out_ms"] / 1000, dur / 2)
    parts = [f"atrim=0:{dur:.3f}", "asetpts=PTS-STARTPTS", "aresample=48000", "aformat=channel_layouts=stereo"]
    if fi > 0:
        parts.append(f"afade=t=in:st=0:d={fi:.3f}")
    if fo > 0:
        parts.append(f"afade=t=out:st={max(0.0, dur - fo):.3f}:d={fo:.3f}")
    return ",".join(parts)


_LOUD_JSON = re.compile(r"\{\s*\"input_i\"[^}]*\}", re.S)
_EBU_I = re.compile(r"I:\s+(-?[0-9.]+|-inf) LUFS")
_EBU_PEAK = re.compile(r"Peak:\s+(-?[0-9.]+|-inf) dBFS")


def _bed_input(spec: dict[str, Any], entry: dict[str, Any]) -> list[str]:
    return ["-stream_loop", "-1", "-ss", f"{spec['start_s']:.3f}", "-i", entry["file"]]


def measure(path: str | Path, runner: Runner | None = None) -> dict[str, float | None]:
    """Integrated loudness (LUFS) and true peak (dBTP) of a file's first audio track."""
    ff = deps.ffmpeg()
    res = (runner or _default_runner)(
        [ff or "ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0", "-af", "ebur128=peak=true",
         "-f", "null", "-"]
    )  # fmt: skip
    text = res.stderr or ""
    tail = text[text.rfind("Summary:") :] if "Summary:" in text else text

    def last(rx: re.Pattern) -> float | None:
        got = rx.findall(tail)
        try:
            return float(got[-1]) if got and got[-1] != "-inf" else None
        except ValueError:
            return None

    return {"integrated_lufs": last(_EBU_I), "true_peak_dbtp": last(_EBU_PEAK)}


def mix(video: str | Path, spec: dict[str, Any], *, duration: float, runner: Runner | None = None) -> dict[str, Any]:
    """Lay the bed under ``video`` in place. Returns what goes on the asset as ``meta.audio``."""
    runner = runner or _default_runner
    ff = deps.ffmpeg()
    if not ff:
        raise ScoreError(deps.ffmpeg_hint())
    entry = get(spec["bed"])
    if entry is None or not Path(entry.get("file") or "").is_file():
        raise ScoreError(f"the bed {spec['bed']!r} isn't in the library (or its file is gone)")
    if digest(Path(entry["file"])) != entry.get("sha256"):
        raise ScoreError(f"the bed {spec['bed']!r} changed on disk since it was booked — book it again")
    if duration <= 0:
        raise ScoreError("the picture has no duration to score")
    chain = _chain(spec, duration)
    # Pass 1: measure the trimmed, faded bed.
    res = runner(
        [ff, "-hide_banner", "-nostats", *_bed_input(spec, entry), "-t", f"{duration:.3f}", "-af",
         f"{chain},loudnorm=I={TARGET_LUFS:g}:TP={TARGET_TP:g}:LRA={TARGET_LRA:g}:print_format=json", "-f", "null", "-"]
    )  # fmt: skip
    m = _LOUD_JSON.search(res.stderr or "")
    if res.returncode != 0 or not m:
        raise ScoreError("couldn't measure the bed's loudness: " + "\n".join((res.stderr or "").splitlines()[-3:]))
    got = json.loads(m.group(0))
    norm = (
        f"loudnorm=I={TARGET_LUFS:g}:TP={TARGET_TP:g}:LRA={TARGET_LRA:g}:measured_I={got['input_i']}"
        f":measured_TP={got['input_tp']}:measured_LRA={got['input_lra']}:measured_thresh={got['input_thresh']}"
        f":offset={got['target_offset']}:linear=true"
    )
    gain = f",volume={spec['gain_db']:g}dB" if spec["gain_db"] else ""
    src = Path(video)
    tmp = src.with_name(f".{src.stem}-scored{src.suffix}")
    res = runner(
        [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), *_bed_input(spec, entry),
         "-filter_complex", f"[1:a]{chain},{norm}{gain},aresample=48000,aformat=channel_layouts=stereo[a]",
         "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", str(AUDIO_BITRATE), "-ar", "48000",
         "-ac", "2", "-t", f"{duration:.3f}", "-movflags", "+faststart", str(tmp)]
    )  # fmt: skip
    if res.returncode != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise ScoreError("ffmpeg couldn't lay the bed: " + "\n".join((res.stderr or "").splitlines()[-4:]))
    tmp.replace(src)
    loud = measure(src, runner)
    return {
        "bed": entry["id"],
        "title": entry["title"],
        "artist": entry.get("artist", ""),
        "license": entry["license"],
        "license_url": entry.get("license_url", ""),
        "source": entry.get("source", ""),
        "credit": entry.get("credit", ""),
        "sha256": entry["sha256"],
        "gain_db": spec["gain_db"],
        "fade_in_ms": spec["fade_in_ms"],
        "fade_out_ms": spec["fade_out_ms"],
        "start_s": spec["start_s"],
        **loud,
    }


def summary(meta_audio: dict[str, Any]) -> str:
    i, tp = meta_audio.get("integrated_lufs"), meta_audio.get("true_peak_dbtp")
    level = (f"{i:.1f} LUFS" if i is not None else "loudness unmeasured") + (
        f", {tp:.1f} dBTP" if tp is not None else ""
    )
    warn = ""
    if i is not None and abs(i - (TARGET_LUFS + meta_audio.get("gain_db", 0))) > 1.5:
        warn = f" ⚠ off the {TARGET_LUFS + meta_audio.get('gain_db', 0):g} LUFS target"
    if tp is not None and tp > -1.0:
        warn += " ⚠ true peak above -1 dBTP"
    return f"audio: “{meta_audio.get('title')}” ({meta_audio.get('license')}) at {level}{warn}. Credit: {meta_audio.get('credit')}"

"""score.py — licensed music beds under renders and montages (#19)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import campaign
import pytest
from campaign import deps, master, paths, render, score, store
from conftest import have_ffmpeg


# ── the catalog ──────────────────────────────────────────────────────────────
def test_the_catalog_is_licensed_end_to_end():
    for kind in ("music", "fx"):
        entries = score.catalog_entries(kind)
        assert len(entries) > 40
        for e in entries:
            assert e["license"] and e["source"].startswith("http"), e["title"]
            if "BY" in e["license"]:
                assert e["credit"] and "{title}" not in e["credit"], e["title"]


def test_suggest_ranks_by_preferred_tags_and_spreads_artists():
    got, skipped = score.suggest("music", prefer="synth pulse", limit=4)
    assert len(got) == 4 and skipped == 0
    assert {"synth", "pulse"} & set(got[0]["tags"].split())
    assert len({e["artist"] for e in got}) >= 2, "a shortlist favours different artists"


def test_suggest_skips_what_the_campaign_already_used_and_what_to_avoid():
    first, _ = score.suggest("music", prefer="synth pulse", limit=1)
    got, skipped = score.suggest("music", prefer="synth pulse", used_sources={first[0]["source"]}, limit=10)
    assert skipped == 1 and first[0]["title"] not in {e["title"] for e in got}
    got, _ = score.suggest("music", avoid=["Scott Buckley"], limit=10)
    assert all(e["artist"] != "Scott Buckley" for e in got)
    assert score.suggest("music", match="zzzz-nothing")[0] == []


def test_find_fills_in_a_catalog_title():
    e = score.find("origami")
    assert e and e["artist"] == "Scott Buckley" and e["license"] == "CC BY 4.0" and "Origami" in e["credit"]


# ── the library ──────────────────────────────────────────────────────────────
def _tone(path: Path, seconds: float = 6.0, volume: float = 0.2) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
         "-f", "lavfi", "-i", f"anoisesrc=d={seconds}:a=0.05", "-filter_complex",
         f"[0:a][1:a]amix=inputs=2,volume={volume}", "-ac", "2", "-ar", "44100", str(path)],
        check=True,
    )  # fmt: skip
    return path


needs_ffmpeg = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")


@pytest.fixture
def real_ff(monkeypatch):
    monkeypatch.setattr(deps, "ffmpeg", lambda: shutil.which("ffmpeg"))
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))


@needs_ffmpeg
def test_add_refuses_unlicensed_or_unattributable_audio(tmp_path, real_ff):
    wav = _tone(tmp_path / "t.wav")
    with pytest.raises(score.ScoreError, match="no licence"):
        score.add(file=str(wav), title="Mystery track")
    with pytest.raises(score.ScoreError, match="isn't an open licence"):
        score.add(file=str(wav), title="Stock", license="Standard licence", source="https://example.com/t")
    with pytest.raises(score.ScoreError, match="needs its artist"):
        score.add(file=str(wav), title="Thing", license="CC BY 4.0", source="https://example.com/t")
    with pytest.raises(score.ScoreError, match="give source"):
        score.add(file=str(wav), title="Thing", license="CC0")
    with pytest.raises(score.ScoreError, match="no audio track"):
        (tmp_path / "x.mp3").write_bytes(b"not audio")
        score.add(file=str(tmp_path / "x.mp3"), title="X", license="CC0", source="https://example.com/x")
    assert score.library() == {}


@needs_ffmpeg
def test_a_catalog_title_books_with_its_licence_and_credit(tmp_path, real_ff):
    e = score.add(file=str(_tone(tmp_path / "o.wav")), title="Origami")
    assert e["id"] == "origami" and e["license"] == "CC BY 4.0" and e["from_catalog"]
    assert e["credit"].startswith("'Origami' by Scott Buckley") and len(e["sha256"]) == 64
    assert Path(e["file"]).is_file() and score.get("origami")["file"] == e["file"]
    assert score.credit_lines([e, e]) == [f"{e['credit']} ({e['source']} · {e['license_url']})"]


def test_normalize_checks_the_spec(tmp_path, monkeypatch):
    monkeypatch.setattr(score, "get", lambda bed: {"id": bed, "duration_s": 30} if bed == "known" else None)
    assert score.normalize("known") == {
        "bed": "known",
        "gain_db": 0.0,
        "fade_in_ms": 300,
        "fade_out_ms": 1500,
        "start_s": 0.0,
    }
    with pytest.raises(score.ScoreError, match="no bed 'nope'"):
        score.normalize({"bed": "nope"})
    with pytest.raises(score.ScoreError, match="unknown key"):
        score.normalize({"bed": "known", "volume": 3})
    with pytest.raises(score.ScoreError, match="gain_db 12 is outside"):
        score.normalize({"bed": "known", "gain_db": 12})
    assert score.normalize(None) is None


def test_render_refuses_audio_on_a_gif_and_reserves_room_under_a_cap(monkeypatch):
    monkeypatch.setattr(score, "get", lambda bed: {"id": bed, "duration_s": 30})
    with pytest.raises(render.RenderError, match="audio goes under an mp4"):
        render.normalize_output({"name": "g", "format": "gif", "audio": "known"}, {}, 10.0)
    spec = render.normalize_output(
        {"name": "c", "format": "mp4", "audio": "known", "limit": "github_attachment_video_free"}, {}, 20.0
    )
    assert spec["max_bytes"] == 10_000_000 - score.reserve_bytes(20.0)
    assert spec["audio"]["bed"] == "known"


# ── the real thing ───────────────────────────────────────────────────────────
@pytest.mark.integration
@needs_ffmpeg
def test_real_bed_under_a_render_is_normalised_credited_and_passes_the_master_check(tmp_path, real_ff, registry):
    """campaign_render with audio: the bed loops under the picture, lands near -14 LUFS under
    -1 dBTP, the master check passes with AAC 48 kHz stereo, and the asset records the licence."""
    campaign.register(registry)
    c = store.create_campaign("Launch")
    d = paths.campaign_dir(c["id"], "Launch")
    take = d / "take.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=8",
         "-pix_fmt", "yuv420p", "-c:v", "libx264", str(take)],
        check=True,
    )  # fmt: skip
    a = store.add_asset(c["id"], "clip", "take", path=str(take), status="captured")
    bed = score.add(file=str(_tone(tmp_path / "bed.wav", seconds=3.0, volume=0.05)), title="Test bed",
                    license="CC0 1.0", source="https://example.com/test-bed")  # fmt: skip
    out = registry.tool("campaign_render").invoke(
        {
            "asset_id": a["id"],
            "outputs": [
                {
                    "name": "scored",
                    "format": "mp4",
                    "bookends": "none",
                    "audio": {"bed": bed["id"], "fade_out_ms": 1000},
                }
            ],
        }  # fmt: skip
    )
    assert "audio: “Test bed” (CC0 1.0)" in out, out
    assert "master ✓" in out and "AAC 48 kHz stereo" in out, out
    clip = next(x for x in store.list_assets(c["id"]) if x["kind"] == "clip" and x["id"] != a["id"])
    used = clip["meta"]["audio"]
    assert used["sha256"] == bed["sha256"] and used["license"] == "CC0 1.0"
    assert abs(used["integrated_lufs"] - score.TARGET_LUFS) <= 1.0, used
    assert used["true_peak_dbtp"] <= -1.0, used
    checked = master.check(clip["path"])
    assert checked["ok"] and checked["audio"], checked["problems"]
    dur = render.probe(clip["path"])["duration_s"]
    assert 7.8 <= dur <= 8.2, "the 3 s bed loops under the whole 8 s picture"
    credits = registry.tool("campaign_score").invoke({"action": "credits", "campaign_id": c["id"]})
    assert "Test bed" in credits and "example.com/test-bed" in credits

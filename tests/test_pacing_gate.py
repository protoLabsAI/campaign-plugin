"""The pacing gate (#67): channel length budgets, holds that keep a long or static clip out of review,
the weakest-window report and the words-only script read (after Cinetic Studio's tempo review)."""

from __future__ import annotations

import shutil
import subprocess

import campaign
import pytest
from campaign import deps, paths, pacing, render, store
from conftest import have_ffmpeg


def _by_rule(rows):
    return {r["rule"]: r for r in rows}


def _holds(**kw):
    base = dict(duration=20.0, total=20.0, changed=[1.0 + i for i in range(18)], captions=[], bookend_share=0.0,
                bookends="none")  # fmt: skip
    return pacing.holds(**{**base, **kw})


# ── pure rules ───────────────────────────────────────────────────────────────
def test_a_busy_short_clip_is_not_held():
    assert _holds() == []


def test_a_long_static_clip_is_held_naming_each_measurement():
    held = _holds(
        duration=98.0, total=98.0, changed=[8.0, 8.1, 40.0],
        captions=[{"text": "Watch", "out_start": 0.0, "out_end": 116.0}],
    )  # fmt: skip
    text = " | ".join(held)
    assert "nothing visibly changes in the first 8.0s" in text
    assert "58.0s with no visible change at 40.0–98.0s" in text
    assert "caption 1 stays up 116.0s" in text
    assert "98.0s long for a teaser (budget 30s, hold past 60s" in text


def test_a_longer_channel_lifts_the_length_hold_and_bookends_are_checked():
    assert not any("long for" in h for h in _holds(total=150.0, duration=150.0, channel="walkthrough",
                                                    changed=[1.0 + i for i in range(149)]))  # fmt: skip
    assert any("bookends are 50%" in h for h in _holds(bookend_share=0.5))
    # opening on the brand intro is a warn (use bookends: short), not a hold
    assert _holds(changed=[9.0 + i for i in range(11)], bookends="brand") == []


def test_a_short_fully_static_clip_is_not_held_for_its_opening_but_a_long_one_is():
    assert _holds(duration=4.0, total=4.0, changed=[]) == []
    held = _holds(duration=8.0, total=8.0, changed=[])
    assert held and "the whole clip" in held[0]


def test_unmeasured_frames_never_hold():
    assert _holds(changed=None) == []


def test_the_length_rule_follows_the_channel():
    rows = _by_rule(
        pacing.rules(duration=40.0, changed=[1.0], captions=[], bookend_share=0.0, bookends="none", channel="x")
    )
    assert rows["length"]["status"] == "pass" and "an x wants 15–45s" in rows["length"]["detail"]
    rows = _by_rule(pacing.rules(duration=40.0, changed=[1.0], captions=[], bookend_share=0.0, bookends="none"))
    assert rows["length"]["status"] == "warn" and "a teaser wants 15–30s" in rows["length"]["detail"]


def test_windows_find_the_weakest_and_strongest_stretch():
    samples = [(round((i + 1) / 10, 2), 0.2 if i < 30 else (0.0 if i < 60 else 0.05)) for i in range(99)]
    w = pacing.windows(samples, 10.0)
    assert 0.0 <= w["strongest"]["start"] < 1.1 and w["strongest"]["moving"] == pytest.approx(0.2)
    assert 3.0 <= w["weakest"]["start"] <= 4.1 and w["weakest"]["moving"] == 0.0
    assert pacing.windows(samples[:20], 2.0) is None, "too short for two windows"
    assert "weakest 2s" in pacing.window_text(w)


def test_the_script_reads_the_captions_alone_in_order():
    caps = [
        {"text": "Then this", "out_start": 4.0, "out_end": 6.0},
        {"text": "First", "out_start": 1.0, "out_end": 3.0},
    ]
    assert pacing.script(caps) == ["1.0–3.0s  First", "4.0–6.0s  Then this"]
    text = pacing.report_text({"rules": [], "script": pacing.script(caps), "held": ["x"], "windows": None})
    assert "could a viewer explain the product" in text and "HELD from review — x" in text and "keep_pacing" in text


def test_channel_comes_from_the_spec_or_the_kind():
    assert pacing.channel_of({"meta": {"spec": {"channel": "linkedin"}}}) == "linkedin"
    assert pacing.channel_of({"kind": "montage", "meta": {"output": {}}}) == "launch"
    assert pacing.channel_of({"kind": "clip", "meta": {}}) == "teaser"


def test_render_and_montage_refuse_an_unknown_channel_and_bed():
    with pytest.raises(render.RenderError, match="channel must be one of"):
        render.normalize_output({"name": "a", "format": "mp4", "channel": "tiktok"}, {}, 10.0)
    assert render.normalize_output({"name": "a", "format": "mp4", "channel": "x"}, {}, 10.0)["channel"] == "x"
    from campaign import montage

    with pytest.raises(montage.MontageError) as e:
        montage.normalize_output({"channel": "tiktok", "audio": "no-such-bed"})
    problems = " | ".join(e.value.problems)
    assert "output.channel must be one of" in problems and "no bed 'no-such-bed'" in problems
    assert montage.normalize_output({"channel": "walkthrough"})["audio"] is None


# ── the gate ─────────────────────────────────────────────────────────────────
@pytest.fixture
def tools(registry):
    campaign.register(registry)
    return registry


def _held_clip():
    c = store.create_campaign("Launch")
    d = paths.campaign_dir(c["id"], "Launch")
    p = d / "slow.mp4"
    p.write_bytes(b"x" * 100)
    a = store.add_asset(c["id"], "clip", "slow", path=str(p), status="rendered")
    meta = {"pacing": {"held": ["58.0s with no visible change at 40.0–98.0s (hold past 10s)"]}}
    store.update_asset(a["id"], meta=meta, notes="HELD by pacing: 58.0s with no visible change")
    return a


def test_a_held_clip_is_refused_for_review_until_kept_with_a_reason(tools):
    a = _held_clip()
    out = tools.tool("campaign_asset_update").invoke({"asset_id": a["id"], "status": "ready_for_review"})
    assert "Not updated" in out and "pacing HELD it" in out and "58.0s with no visible change" in out
    assert store.get_asset(a["id"])["status"] == "rendered"
    out = tools.tool("campaign_asset_update").invoke(
        {"asset_id": a["id"], "status": "ready_for_review", "keep_pacing": "a reading hold over the full reply"}
    )
    row = store.get_asset(a["id"])
    assert row["status"] == "ready_for_review", out
    assert row["meta"]["pacing_kept"]["reason"] == "a reading hold over the full reply"
    assert row["notes"].startswith("Pacing held it; kept on purpose")


def test_the_operator_can_still_approve_a_held_clip_they_were_shown():
    a = _held_clip()
    store.update_asset(a["id"], status="ready_for_review", allow_failed_take=False, meta={
        **store.get_asset(a["id"])["meta"], "pacing_kept": {"reason": "agent kept it"}})  # fmt: skip
    # the operator's gate doesn't re-check pacing, even with the keep reason gone again
    store.update_asset(a["id"], meta={"pacing": {"held": ["58.0s with no visible change"]}})
    assert store.review(a["id"], "approve", "fine by me")["status"] == "approved"


def test_a_clip_with_no_pacing_record_is_not_held():
    c = store.create_campaign("Launch")
    p = paths.campaign_dir(c["id"], "Launch") / "ok.mp4"
    p.write_bytes(b"x")
    a = store.add_asset(c["id"], "clip", "ok", path=str(p), status="rendered")
    assert store.update_asset(a["id"], status="ready_for_review")["status"] == "ready_for_review"


# ── the real thing ───────────────────────────────────────────────────────────
@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
def test_real_static_clip_is_measured_held_and_its_final_hold_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(deps, "ffmpeg", lambda: shutil.which("ffmpeg"))
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))
    clip = tmp_path / "static.mp4"
    # 1 s of a moving box, then 14 s of nothing.
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30:d=15", "-vf",
         "drawbox=x='mod(t*300,280)':y=60:w=40:h=40:color=white:t=fill:enable='lt(t,1)'",
         "-pix_fmt", "yuv420p", "-c:v", "libx264", str(clip)],
        check=True,
    )  # fmt: skip
    asset = {"path": str(clip), "duration_s": 15.0, "kind": "clip", "meta": {}}
    report = pacing.measure_asset(asset)
    assert any("with no visible change" in h for h in report["held"]), report["held"]
    assert report["windows"]["weakest"]["moving"] == 0.0 and report["windows"]["strongest"]["moving"] > 0
    # The same file with its last 12 s declared a deliberate final hold: nothing left to hold.
    kept = pacing.measure_asset({**asset, "meta": {"spec": {"hold": 12}}})
    assert not any("with no visible change" in h for h in kept["held"]), kept["held"]


def test_a_re_measure_that_clears_the_hold_clears_the_held_note(tools, monkeypatch):
    from campaign import tools as toolsmod

    a = _held_clip()
    monkeypatch.setattr(pacing, "measure_asset", lambda asset: {"rules": [], "held": [], "windows": None, "script": []})
    toolsmod._store_pacing(a["id"])
    row = store.get_asset(a["id"])
    assert row["notes"] == "" and row["meta"]["pacing"]["held"] == []
    assert store.update_asset(a["id"], status="ready_for_review")["status"] == "ready_for_review"


@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg/ffprobe not installed")
def test_real_replacing_the_file_re_measures_instead_of_keeping_the_old_hold(tools, monkeypatch):
    monkeypatch.setattr(deps, "ffmpeg", lambda: shutil.which("ffmpeg"))
    monkeypatch.setattr(deps, "ffprobe", lambda: shutil.which("ffprobe"))
    a = _held_clip()
    # A bookended render: pacing measured the raw master beside it, with its captions.
    old_master = paths.campaign_dir(a["campaign_id"], "Launch") / "old-raw.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30:d=20",
         "-pix_fmt", "yuv420p", "-c:v", "libx264", str(old_master)],
        check=True,
    )  # fmt: skip
    store.update_asset(a["id"], meta={**store.get_asset(a["id"])["meta"], "pacing_kept": {"reason": "old file"},
                                      "unbookended": str(old_master), "bookends": "short",
                                      "caption_timing": [{"text": "x", "out_start": 0, "out_end": 19}],
                                      "spec": {"name": "c", "hold": 3}})  # fmt: skip
    # A refused move changes nothing: a static replacement is held, so the status move is refused…
    still = paths.campaign_dir(a["campaign_id"], "Launch") / "still.mp4"
    shutil.copy(old_master, still)
    out = tools.tool("campaign_asset_update").invoke(
        {"asset_id": a["id"], "path": str(still), "status": "ready_for_review"}
    )
    row = store.get_asset(a["id"])
    assert "Not updated" in out and row["path"] == a["path"] and row["meta"]["pacing_kept"]["reason"] == "old file"
    busy = paths.campaign_dir(a["campaign_id"], "Launch") / "busy.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=6",
         "-pix_fmt", "yuv420p", "-c:v", "libx264", str(busy)],
        check=True,
    )  # fmt: skip
    out = tools.tool("campaign_asset_update").invoke(
        {"asset_id": a["id"], "path": str(busy), "status": "ready_for_review"}
    )
    row = store.get_asset(a["id"])
    assert row["status"] == "ready_for_review", out
    assert row["meta"]["pacing"]["held"] == [] and "pacing_kept" not in row["meta"]
    assert "HELD" not in (row["notes"] or "")
    # …and the old render's file facts were retired, not used to measure the new file.
    assert "unbookended" not in row["meta"] and "caption_timing" not in row["meta"]
    assert row["meta"]["replaced"]["unbookended"] == str(old_master) and "hold" not in row["meta"]["spec"]


def test_the_held_line_keeps_other_notes():
    from campaign import tools as toolsmod

    assert (
        toolsmod._with_held("retake of #12, operator asked for it", ["x"])
        == "HELD by pacing: x\nretake of #12, operator asked for it"
    )
    assert toolsmod._with_held("VIOLATES: too big", ["x"]) == "VIOLATES: too big\nHELD by pacing: x"
    assert toolsmod._with_held("HELD by pacing: old\nretake of #12", []) == "retake of #12"
    assert (
        toolsmod._with_held("VIOLATES: too big\nHELD by pacing: old", ["new"])
        == "VIOLATES: too big\nHELD by pacing: new"
    )


def test_a_keep_reason_with_backslashes_is_stored_verbatim(tools):
    a = _held_clip()
    why = r"reply reads C:\\Users\\demo\\notes.txt in full; \\d is literal"
    out = tools.tool("campaign_asset_update").invoke(
        {"asset_id": a["id"], "status": "ready_for_review", "keep_pacing": why}
    )
    row = store.get_asset(a["id"])
    assert row["status"] == "ready_for_review", out
    assert row["meta"]["pacing_kept"]["reason"] == why and why in row["notes"]


def test_re_measuring_a_kept_clip_does_not_flag_it_held_again(tools, monkeypatch):
    from campaign import tools as toolsmod

    a = _held_clip()
    tools.tool("campaign_asset_update").invoke(
        {"asset_id": a["id"], "status": "ready_for_review", "keep_pacing": "reading hold"}
    )
    held = {"rules": [], "held": ["58.0s with no visible change"], "windows": None, "script": []}
    monkeypatch.setattr(pacing, "measure_asset", lambda asset: held)
    toolsmod._store_pacing(a["id"])
    row = store.get_asset(a["id"])
    assert "HELD by pacing" not in row["notes"] and row["notes"].startswith("Pacing held it; kept on purpose")

"""Must-haves (#79): what an asset is held to before the agent may offer it for review."""

from __future__ import annotations

import sqlite3

import campaign
import pytest
from campaign import must_have, paths, produce, store


def _row(**kw):
    return {"width": 1080, "height": 1920, "duration_s": 12.3, "path": "/m/a.mp4", "size_bytes": 9, "meta": {}, **kw}


@pytest.mark.parametrize(
    ("line", "met"),
    [
        ("1080x1920", True), ("1080 × 1920 px", True), ("1920x1080", False),
        ("9:16", True), ("16:9", False), ("9:16 vertical", True),
        ("12 seconds", True), ("12s long", True), ("11 seconds", False), ("12.", None),
        ("under 12 seconds", False), ("at most 15 s", True), ("at least 15 s", False), ("about 14 seconds", True),
        ("10-15 s", True), ("between 15 and 20 seconds", False),
        ("the lamp stays off for 12 seconds", None), ("1080x1920 with the logo", None), ("0:12", None),
        ("60 fps", None),
    ],
)  # fmt: skip
def test_only_a_whole_line_the_facts_settle_is_measured(line, met):
    found = must_have.measure(line, _row())
    assert (found[0] if found else None) is met


def test_fps_comes_from_the_master_check_and_words_from_the_burned_in_captions():
    row = _row(meta={"master": {"fps": 30.0}, "caption_timing": [{"text": "Doors open at 7!", "out_start": 2.0}]})
    assert must_have.measure("30 fps", row) == (True, "30 fps")
    assert must_have.measure("60 frames per second", row)[0] is False
    assert must_have.measure('"doors open at 7"', row)[0] is True
    # whole words only, and words that aren't a caption may be in the footage: ask, don't fail
    assert must_have.measure('"doors open at"', row)[0] is True
    assert must_have.measure('"oors open"', row) is None
    assert must_have.measure('"Free entry"', row) is None


def test_unknown_facts_ask_instead_of_passing():
    row = _row(width=0, height=0, duration_s=0)
    assert must_have.measure("1080x1920", row) is None and must_have.measure("12 seconds", row) is None


def test_clean_takes_lists_text_and_json_and_refuses_the_rest():
    assert must_have.clean("- 9:16\n\n* 12 s\n9:16") == ["9:16", "12 s"]
    assert must_have.clean('["a  b"]') == ["a b"] and must_have.clean(None) == []
    for bad in ([1], {"a": 1}, "[1", [f"line {i}" for i in range(13)], ["x" * 201]):
        with pytest.raises(ValueError):
            must_have.clean(bad)


@pytest.fixture
def tools(registry):
    campaign.register(registry)
    return registry


def _clip(c, name="a.mp4", **kw):
    p = paths.campaign_dir(c["id"], c["name"]) / name
    p.write_bytes(b"x" * 100)
    base = dict(path=str(p), status="rendered", width=1080, height=1920, duration_s=12.0, size_bytes=100)
    return store.add_asset(c["id"], "clip", name, **{**base, **kw})


def _update(tools, **kw):
    return tools.tool("campaign_asset_update").invoke(kw)


def test_the_gate_names_the_line_and_the_real_value_then_lets_an_answered_file_through(tools):
    c = store.create_campaign("Launch")
    a = _clip(c, must_have=["1920x1080", "the row lands on the board"])
    out = _update(tools, asset_id=a["id"], status="ready_for_review")
    assert "must-have 1 (1920x1080) isn't so: the file is 1080×1920" in out and "2. the row lands" in out
    assert "measured, not answered" in _update(tools, asset_id=a["id"], must_have_answers={"1": "it is, trust me"})
    assert "needs where it can be seen" in _update(tools, asset_id=a["id"], must_have_answers={"2": "yes"})
    assert "no must-have '3'" in _update(tools, asset_id=a["id"], must_have_answers={"3": "at 0:03, top left"})
    assert store.get_asset(a["id"])["status"] == "rendered"
    out = _update(tools, asset_id=a["id"], must_have=["1080x1920", "the row lands on the board"],
                  must_have_answers='{"2": "at 0:11, third column"}', status="ready_for_review")  # fmt: skip
    assert out.startswith("Updated"), out
    detail = tools.tool("campaign_asset").invoke({"asset_id": a["id"]})
    assert "1. ✓ 1080x1920 (1080×1920)" in detail and "2. ✓ the row lands on the board (at 0:11" in detail


def test_a_new_file_starts_unanswered(tools):
    c = store.create_campaign("Launch")
    a = _clip(c, must_have=["the row lands"])
    _update(tools, asset_id=a["id"], must_have_answers={"1": "at 0:11, third column"})
    assert must_have.problems(["the row lands"], store.get_asset(a["id"])) == []
    p = paths.campaign_dir(c["id"], c["name"]) / "b.mp4"
    p.write_bytes(b"y" * 90)
    store.update_asset(a["id"], path=str(p), size_bytes=90)
    with pytest.raises(ValueError, match="the row lands"):
        store.update_asset(a["id"], status="ready_for_review")


def test_renders_take_the_list_of_what_they_were_made_from_but_stills_dont(tools):
    c = store.create_campaign("Launch")
    take = _clip(c, "take.mp4", must_have=["under 10 seconds"])
    cut = _clip(c, "cut.mp4", parent_id=take["id"])
    assert store.must_have_of(cut) == (["under 10 seconds"], take["id"])
    assert "the file is 12.0 s" in _update(tools, asset_id=cut["id"], status="ready_for_review")
    assert f"Must have (from #{take['id']})" in tools.tool("campaign_asset").invoke({"asset_id": cut["id"]})
    for kind in ("still", "gif"):
        assert store.must_have_of({**cut, "kind": kind}) == ([], 0)
    own = _clip(c, "own.mp4", parent_id=take["id"], must_have=["12 seconds"])
    assert store.update_asset(own["id"], status="ready_for_review")["status"] == "ready_for_review"


@pytest.mark.parametrize("kind", ["gif", "still"])
def test_an_asset_planned_as_a_gif_or_still_passes_its_list_to_the_one_rendered_from_it(tools, kind):
    c = store.create_campaign("Launch")
    planned = store.add_asset(c["id"], kind, "planned", must_have=["320x240"])
    p = paths.campaign_dir(c["id"], c["name"]) / f"made.{kind}"
    p.write_bytes(b"x" * 100)
    facts = dict(path=str(p), status="rendered", width=640, height=360, duration_s=3.0, size_bytes=100)
    made = store.add_asset(c["id"], kind, "made", parent_id=planned["id"], **facts)
    assert store.must_have_of(store.get_asset(made["id"])) == (["320x240"], planned["id"])
    assert "320x240" in _update(tools, asset_id=made["id"], status="ready_for_review")
    other = {"gif": "still", "still": "gif"}[kind]
    assert store.must_have_of({**store.get_asset(made["id"]), "kind": other}) == ([], 0)


@pytest.mark.parametrize("line, held", [("the row lands on the board", True), ("under 30 seconds", False)])
def test_a_video_job_says_when_a_must_have_keeps_its_cut_from_review(line, held):
    c = store.create_campaign("Launch")
    take = _clip(c, "take.mp4", must_have=[line])
    cut = dict(path=take["path"], size_bytes=100, width=1080, height=1920, duration_s=12.0)
    job = {"id": "j1", "status": "done", "take": {"asset_id": take["id"]}, "inputs": {"title": "Demo"},
           "outputs": {}, "log": []}  # fmt: skip
    job["inputs"] |= {"quality": "2k", "intro": "", "outro": ""}
    produce._deliver(job, c, {"final": cut, "gh": cut}, produce.Hooks())
    final = store.get_asset(job["delivery"]["assets"]["final"])
    assert final["status"] == ("rendered" if held else "ready_for_review")
    for text in (produce.completion_prompt(job), produce.summary(job)):
        assert (line in text and f"#{final['id']}" in text) is held
    assert ("passed every self-review gate" in produce.completion_prompt(job)) is not held


def test_another_file_under_a_ready_asset_has_to_pass_again(tools):
    c = store.create_campaign("Launch")
    a = _clip(c, "a.mp4", must_have=["the row lands"])
    _update(tools, asset_id=a["id"], must_have_answers={"1": "at 0:11, third column"}, status="ready_for_review")
    assert "no longer" not in _update(tools, asset_id=a["id"], title="New title")
    assert store.get_asset(a["id"])["status"] == "ready_for_review"
    b = _clip(c, "b.mp4")
    out = _update(tools, asset_id=a["id"], path=b["path"])
    assert "no longer up for review" in out and store.get_asset(a["id"])["status"] == "rendered"
    free = _clip(c, "free.mp4")  # nothing to answer: a good file keeps its place
    store.update_asset(free["id"], status="ready_for_review")
    assert store.update_asset(free["id"], path=b["path"])["status"] == "ready_for_review"
    out = _update(tools, asset_id=free["id"], path="")
    assert "it has no file now" in out and "new file" not in out
    assert store.get_asset(free["id"])["status"] == "planned"


def test_a_parent_loop_ends():
    c = store.create_campaign("Launch")
    a = _clip(c, "a.mp4")
    b = _clip(c, "b.mp4", parent_id=a["id"])
    store.set_meta_paths(a["id"], parent_id=b["id"])
    assert store.must_have_of(store.get_asset(a["id"])) == ([], 0)


def test_the_operator_is_never_held_and_an_approved_list_is_frozen():
    c = store.create_campaign("Launch")
    a = _clip(c, must_have=["1 second"])
    assert store.review(a["id"], "approve")["status"] == "approved"
    with pytest.raises(ValueError, match="must_have"):
        store.update_asset(a["id"], must_have=[])


def test_a_copy_keeps_the_list_and_its_answers(tools):
    c, d = store.create_campaign("Launch"), store.create_campaign("Best")
    a = _clip(c, must_have=["the row lands"])
    _update(tools, asset_id=a["id"], must_have_answers={"1": "at 0:11, third column"}, status="ready_for_review")
    copy = store.clone_asset({**store.get_asset(a["id"]), "path": "/elsewhere/a.mp4"}, d["id"], 0)
    assert copy["must_have"] == ["the row lands"] and must_have.problems(copy["must_have"], copy) == []


def test_an_older_database_gains_the_column():
    c = store.create_campaign("Launch")
    a = _clip(c)
    conn = sqlite3.connect(store.db_path())
    conn.execute("ALTER TABLE assets DROP COLUMN must_have")
    conn.commit()
    conn.close()
    assert store.get_asset(a["id"])["must_have"] == []


def test_two_connections_may_upgrade_the_database_at_once(monkeypatch):
    _clip(store.create_campaign("Launch"))
    real = sqlite3.connect

    class Late(sqlite3.Connection):
        """Sees the columns as they were before the other connection added them."""

        def execute(self, sql, *a):
            return super().execute("SELECT 'id' AS name" if sql.startswith("PRAGMA table_info") else sql, *a)

    monkeypatch.setattr(store.sqlite3, "connect", lambda *a, **k: real(*a, **k, factory=Late))
    store.connect().close()

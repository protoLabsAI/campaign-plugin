"""Notes pinned to a moment (#80): the operator writes them, the agent answers, both frames are kept."""

from __future__ import annotations

import subprocess
from pathlib import Path

import campaign
import pytest
from campaign import deps, notes, paths, store
from conftest import have_ffmpeg
from conftest import sent_note as _sent
from test_open_link import AUTH, GatedApp

API = "/api/plugins/campaign"


@pytest.fixture
def app(registry):
    campaign.register(registry)
    registry.http = GatedApp(registry).client
    return registry


@pytest.fixture
def camp(monkeypatch, request):
    if "real" not in request.node.name:  # the files are fake: don't start ffmpeg on them
        monkeypatch.setattr(deps, "ffmpeg", lambda *a, **k: None)
    return store.create_campaign("Launch")


def _clip(c, name="a.mp4", **kw):
    p = paths.campaign_dir(c["id"], c["name"]) / name
    p.write_bytes(b"x" * 100)
    base = dict(path=str(p), status="rendered", width=1000, height=500, duration_s=10.0)
    return store.add_asset(c["id"], "clip", name, **{**base, **kw})


def _reopened(note_id):
    return notes._set(notes.reopen(note_id)["id"], ("draft",), state="open")


def _post(app, path, **body):
    return app.http.post(API + path, headers=AUTH, json=body)


def test_only_the_operator_writes_and_closes_a_note(app, camp):
    a = _clip(camp)
    assert app.http.post(f"{API}/assets/{a['id']}/notes", json={"text": "hi"}).status_code == 401
    r = _post(app, f"/assets/{a['id']}/notes", text="The cursor jumps", at_s=4.2, x=0.5, y=0.25)
    n = r.json()["note"]
    assert r.status_code == 200 and (n["state"], n["at_s"], n["x"], n["before"]) == ("draft", 4.2, 0.5, False)
    assert "path" not in " ".join(n), "no filesystem path leaves the server"
    names = {t.name for t in app.tools}
    assert {"campaign_notes", "campaign_note_answer"} <= names
    assert not [t for t in names if "note" in t and t not in ("campaign_notes", "campaign_note_answer")]


@pytest.mark.parametrize(
    "bad",
    [
        dict(text="  "),
        dict(text="t", at_s=99),
        dict(text="t", at_s=-1),
        dict(text="t", x=0.5),
        dict(text="t", x=2, y=0),
    ],
)
def test_a_note_off_the_clip_is_refused(app, camp, bad):
    a = _clip(camp)
    assert _post(app, f"/assets/{a['id']}/notes", **bad).status_code == 400
    assert notes.listing(camp["id"], drafts=True) == []


def test_missing_assets_and_notes_are_404(app, camp):
    assert _post(app, "/assets/99/notes", text="t").status_code == 404
    assert app.http.get(f"{API}/assets/{2**70}/notes", headers=AUTH).status_code == 404
    assert _post(app, "/notes/9", action="accept").status_code == 404
    assert app.http.delete(f"{API}/notes/9", headers=AUTH).status_code == 404


def test_the_round_trip_note_to_answer_to_reopen_to_accepted(app, camp):
    a, b = _clip(camp), _clip(camp, "b.mp4")
    n = _sent(a["id"], "The cursor jumps", 4.2, 0.5, 0.25)
    read = app.tool("campaign_notes").invoke({"campaign_id": camp["id"]})
    assert f"note {n['id']} [open] on #{a['id']} at 0:04.2 (4.20s), 50% across, 25% down (px 500, 125)" in read
    ans = app.tool("campaign_note_answer")
    assert "say where" in ans.invoke({"note_id": n["id"], "did": "Smoothed the move", "asset_id": b["id"]})
    assert "say what you did" in ans.invoke({"note_id": n["id"], "did": "done"})
    out = ans.invoke({"note_id": n["id"], "did": "Smoothed the move", "asset_id": b["id"], "at": 3.9})
    assert f"Every note on #{a['id']} is answered" in out
    assert "no longer open" in ans.invoke({"note_id": n["id"], "did": "Something else", "asset_id": b["id"], "at": 1})
    assert notes.counts(camp["id"]) == {b["id"]: {"draft": 0, "open": 0, "answered": 1}}, (
        "answered: look at the new clip"
    )
    rows = app.http.get(f"{API}/campaigns/{camp['id']}/assets", headers=AUTH).json()["assets"]
    assert {r["id"]: r["pinned"]["answered"] for r in rows} == {a["id"]: 0, b["id"]: 1}
    shown = app.http.get(f"{API}/assets/{b['id']}/notes", headers=AUTH).json()["notes"]
    assert shown[0]["answer"] == "Smoothed the move" and shown[0]["answer_at_s"] == 3.9
    r = _post(app, f"/notes/{n['id']}", action="reopen", text="Still jumps at the end")
    assert r.json()["note"]["text"] == "The cursor jumps\nStill jumps at the end"
    assert app.tool("campaign_notes").invoke({"campaign_id": camp["id"]}) == "No open notes.", "not sent yet"
    assert _post(app, f"/assets/{b['id']}/notes/send").json()["sent"] == 1
    assert "REOPENED, earlier answer" in app.tool("campaign_notes").invoke({"campaign_id": camp["id"]})
    assert _post(app, f"/notes/{n['id']}", action="accept").status_code == 400
    notes.answer(n["id"], "Now one straight move", b["id"], 4.0)
    assert _post(app, f"/notes/{n['id']}", action="accept").json()["note"]["state"] == "accepted"
    assert app.http.delete(f"{API}/notes/{n['id']}", headers=AUTH).status_code == 400, "the record stays"


def test_open_notes_hold_the_asset_and_its_replacement_but_not_the_operator(camp):
    a, b = _clip(camp), _clip(camp, "b.mp4")
    n = _sent(a["id"], "Too fast here", 2)
    with pytest.raises(ValueError, match=f"note {n['id']}"):
        store.update_asset(a["id"], status="ready_for_review")
    with pytest.raises(ValueError, match="answer each"):
        store.update_asset(a["id"], status="superseded", superseded_by=[b["id"]])
    notes.answer(n["id"], "Slowed it to 1x", b["id"], 2)
    store.update_asset(a["id"], status="superseded", superseded_by=[b["id"]])
    _reopened(n["id"])
    with pytest.raises(ValueError, match="aren't all answered"):
        store.update_asset(b["id"], status="ready_for_review")
    notes.answer(n["id"], "Slowed the whole part", b["id"], 2)
    assert store.update_asset(b["id"], status="ready_for_review")["status"] == "ready_for_review"
    _reopened(n["id"])
    assert store.review(b["id"], "approve")["status"] == "approved"


@pytest.mark.parametrize("link", ["script", "take"])
def test_a_remake_waits_for_the_notes_on_the_one_before_it(camp, link):
    take = _clip(camp, "take.mp4")
    old, new = _clip(camp), _clip(camp, "b.mp4")
    gif = store.add_asset(camp["id"], "gif", "g", path=new["path"], status="rendered")
    alone = _clip(camp, "alone.mp4")
    for x in (old, new, gif):
        if link == "take":
            store.set_meta_paths(x["id"], parent_id=take["id"])
        else:
            shot = _clip(camp, f"shot{x['id']}.mp4", script_id=7)  # each re-shoot is its own take
            store.set_meta_paths(x["id"], parent_id=shot["id"])
    n = _sent(old["id"], "Too fast here", 2)
    with pytest.raises(ValueError, match=f"note {n['id']}"):
        store.update_asset(new["id"], status="ready_for_review")
    for other in (gif, alone):  # another kind, and a clip with another origin, aren't its replacement
        assert store.update_asset(other["id"], status="ready_for_review")["status"] == "ready_for_review"
    notes.answer(n["id"], "Slowed it to 1x", new["id"], 2)
    assert store.update_asset(new["id"], status="ready_for_review")["status"] == "ready_for_review"


def test_a_reply_names_the_open_notes_it_cannot_link(app, camp):
    a, b = _clip(camp), _clip(camp, "b.mp4")
    _sent(a["id"], "Too fast here", 2)
    ready = app.tool("campaign_asset_update").invoke({"asset_id": b["id"], "status": "ready_for_review"})
    assert ready.startswith("Updated") and f"notes on #{a['id']} are still open" in ready


def test_notes_move_with_their_asset(app, camp):
    other = store.create_campaign("Other")
    a = _clip(camp)
    n = _sent(a["id"], "Too fast here", 2)
    frame = paths.campaign_dir(camp["id"], camp["name"]) / "notes" / "f.jpg"
    frame.parent.mkdir()
    frame.write_bytes(b"jpg")
    notes._set(n["id"], ("open",), before_path=str(frame))
    store.move_rows({a["id"]: 0}, other["id"])
    assert notes.listing(camp["id"]) == [] and notes.counts(other["id"])[a["id"]]["open"] == 1
    listed = app.tool("campaign_notes").invoke({"campaign_id": other["id"]})
    assert "Too fast here" in listed and f"campaign_view(campaign_id={camp['id']}, path=" in listed
    assert "note" in str(store.status_summary(other["id"])["on_agent"])
    assert notes.answer(n["id"], "Slowed it to 1x", a["id"], 2)["state"] == "answered"


def test_a_picture_that_wont_delete_doesnt_fail_the_removal(app, camp, monkeypatch):
    n = notes.add(_clip(camp)["id"], "Too fast here", 2)
    frame = paths.campaign_dir(camp["id"], camp["name"]) / "f.jpg"
    frame.write_bytes(b"jpg")
    notes._set(n["id"], ("draft",), before_path=str(frame))

    def locked(self, missing_ok=False):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "unlink", locked)
    assert app.http.delete(f"{API}/notes/{n['id']}", headers=AUTH).status_code == 200
    assert notes.get(n["id"]) is None


def test_a_time_never_reads_as_sixty_seconds():
    assert [notes.clock(t) for t in (4.2, 59.94, 59.96, 125)] == ["0:04.2", "0:59.9", "1:00.0", "2:05.0"]


def test_every_event_is_declared():
    manifest = (Path(campaign.__file__).parent / "protoagent.plugin.yaml").read_text()
    assert "- note_changed" in manifest and "- note_answered" in manifest


def test_an_answer_may_decline_but_not_point_at_a_dead_or_foreign_asset(camp):
    other = store.create_campaign("Other")
    a, dead, far = _clip(camp), _clip(camp, "d.mp4"), _clip(other, "f.mp4")
    store.review(dead["id"], "reject")
    n = _sent(a["id"], "Add a logo")
    with pytest.raises(ValueError, match="rejected"):
        notes.answer(n["id"], "It is there now", dead["id"])
    with pytest.raises(ValueError, match="another campaign"):
        notes.answer(n["id"], "It is there now", far["id"])
    done = notes.answer(n["id"], "Left out: the brand kit has no logo for this background")
    assert done["state"] == "answered" and notes.counts(camp["id"]) == {a["id"]: {"draft": 0, "open": 0, "answered": 1}}


def test_status_puts_sent_back_notes_on_the_agent(camp):
    a = _clip(camp)
    _sent(a["id"], "one", 1)
    _sent(a["id"], "two", 2)
    store.review(a["id"], "reject")
    assert "2 notes to answer (campaign_notes)" in [i["why"] for i in store.status_summary(camp["id"])["on_agent"]]


def test_a_draft_is_the_operators_alone_until_it_is_sent(app, camp):
    a = _clip(camp)
    store.update_asset(a["id"], status="ready_for_review")
    app.events.clear()
    n = _post(app, f"/assets/{a['id']}/notes", text="Secret thought", at_s=2).json()["note"]
    read = app.tool("campaign_notes")
    for done in (False, True):
        assert read.invoke({"campaign_id": camp["id"], "include_done": done}) == "No open notes."
    assert "Secret" not in app.tool("campaign_asset").invoke({"asset_id": a["id"]})
    assert "no longer open" in app.tool("campaign_note_answer").invoke({"note_id": n["id"], "did": "fixed it all"})
    assert app.events == [], "nobody is told about a draft"
    assert store.get_asset(a["id"])["status"] == "ready_for_review"
    assert app.http.get(f"{API}/assets/{a['id']}/notes", headers=AUTH).json()["notes"][0]["state"] == "draft"

    url = f"/assets/{a['id']}/notes/send"
    assert app.http.post(API + url).status_code == 401
    r = _post(app, url).json()
    assert r["sent"] == 1 and r["asset"]["status"] == "rejected"
    assert app.events == [("asset_reviewed", {"campaign_id": camp["id"], "asset_id": a["id"], "status": "rejected"})]
    assert "Secret thought" in read.invoke({"campaign_id": camp["id"]})
    why = [i["why"] for i in store.status_summary(camp["id"])["on_agent"]]
    assert why == ["1 note to answer (campaign_notes)"]
    assert _post(app, url).status_code == 400, "nothing left to send"
    assert _post(app, "/assets/999/notes/send").status_code == 404


def test_notes_go_to_the_version_in_play(app, camp):
    a, b = _clip(camp), _clip(camp, "b.mp4")
    store.review(a["id"], "supersede", superseded_by=[b["id"]])
    notes.add(a["id"], "late thought")
    with pytest.raises(ValueError, match="was replaced"):
        notes.send(a["id"])


def test_a_reopened_note_holds_what_comes_after_the_answer(app, camp):
    a, b, c = (_clip(camp, f"{x}.mp4", script_id=3) for x in "abc")
    n = _sent(a["id"], "Too fast", 2)
    notes.answer(n["id"], "Slowed it to 1x", b["id"], 2)
    store.update_asset(a["id"], status="superseded", superseded_by=[b["id"]])
    store.update_asset(b["id"], status="ready_for_review")
    notes.reopen(n["id"], "Still fast")
    other = notes.add(b["id"], "New: too dark", 3)
    asset, sent = notes.send(b["id"])
    assert sent == 2 and asset["status"] == "rejected"
    assert notes.counts(camp["id"])[b["id"]]["open"] == 2
    assert [i["item"][:2] for i in store.status_summary(camp["id"])["on_agent"] if "note" in i["why"]] == [
        f"#{b['id']}"
    ]
    with pytest.raises(ValueError, match="answer each"):
        store.update_asset(b["id"], status="superseded", superseded_by=[c["id"]])
    with pytest.raises(ValueError, match="aren't all answered"):
        store.update_asset(c["id"], status="ready_for_review")
    said = app.tool("campaign_note_answer")
    got = said.invoke({"note_id": n["id"], "did": "Now at half speed", "asset_id": c["id"], "at": 2})
    assert f"1 still open on #{b['id']}" in got
    got = said.invoke({"note_id": other["id"], "did": "Raised the exposure", "asset_id": c["id"], "at": 3})
    assert f"Every note on #{b['id']} is answered" in got
    assert store.update_asset(c["id"], status="ready_for_review")["status"] == "ready_for_review"


def test_a_declined_reopened_note_stays_with_the_version_it_was_reopened_on(app, camp):
    a, b = _clip(camp), _clip(camp, "b.mp4")
    n = _sent(a["id"], "Too fast", 2)
    notes.answer(n["id"], "Slowed it to 1x", b["id"], 3)
    store.update_asset(a["id"], status="superseded", superseded_by=[b["id"]])
    _reopened(n["id"])
    notes.answer(n["id"], "Left it: slower loses the beat")
    assert notes.counts(camp["id"])[b["id"]]["answered"] == 1
    (seen,) = app.http.get(f"{API}/assets/{b['id']}/notes", headers=AUTH).json()["notes"]
    assert (seen["answer"], seen["answer_at_s"]) == ("Left it: slower loses the beat", 3.0)


@pytest.mark.parametrize("reopened", [False, True])
def test_an_asset_stays_while_the_operator_is_still_writing_about_it(camp, reopened):
    a, b = _clip(camp), _clip(camp, "b.mp4")
    if reopened:
        n = _sent(a["id"], "Too fast", 2)
        notes.answer(n["id"], "Left it as it was")
        notes.reopen(n["id"])
    else:
        notes.add(a["id"], "half a thought")
    with pytest.raises(ValueError, match="hasn't finished") as e:
        store.update_asset(a["id"], status="superseded", superseded_by=[b["id"]])
    assert "thought" not in str(e.value)
    assert store.update_asset(b["id"], status="ready_for_review")["status"] == "ready_for_review"
    assert notes.send(a["id"])[1] == 1


def test_a_file_that_went_missing_can_still_be_sent_back(app, camp):
    a = _clip(camp)
    store.update_asset(a["id"], status="ready_for_review")
    Path(a["path"]).unlink()
    with pytest.raises(ValueError, match="no file"):
        notes.add(a["id"], "here", 2)
    assert notes.add(a["id"], "The file is gone")["before_path"] == ""
    assert notes.send(a["id"])[0]["status"] == "rejected"


def test_copy_without_a_file_can_still_be_sent_back(camp):
    copy = store.add_asset(camp["id"], "copy_ref", "Post", spec="social:12")
    notes.add(copy["id"], "Say what it costs")
    asset, sent = notes.send(copy["id"])
    assert sent == 1 and asset["status"] == "rejected"


def test_edit_and_remove_only_while_it_is_a_draft(app, camp):
    a = _clip(camp)
    kept = _sent(a["id"], "already sent")
    assert _post(app, f"/notes/{kept['id']}", action="edit", text="changed").status_code == 400
    assert app.http.delete(f"{API}/notes/{kept['id']}", headers=AUTH).status_code == 400
    notes.answer(kept["id"], "Left it as it was")
    assert _post(app, f"/notes/{kept['id']}", action="reopen").json()["note"]["state"] == "draft"
    assert _post(app, f"/notes/{kept['id']}", action="edit", text="changed").status_code == 400
    assert app.http.delete(f"{API}/notes/{kept['id']}", headers=AUTH).status_code == 400
    assert _post(app, f"/notes/{kept['id']}", action="accept").json()["note"]["state"] == "accepted"
    n = notes.add(a["id"], "typo")
    assert _post(app, f"/notes/{n['id']}", action="accept").status_code == 400
    assert _post(app, f"/notes/{n['id']}", action="edit", text="fixed").json()["note"]["text"] == "fixed"
    assert app.http.delete(f"{API}/notes/{n['id']}", headers=AUTH).json() == {"removed": n["id"]}
    assert [x["id"] for x in notes.listing(camp["id"], drafts=True)] == [kept["id"]]


@pytest.mark.integration
@pytest.mark.skipif(not have_ffmpeg(), reason="needs ffmpeg")
def test_real_frames_are_kept_from_both_moments_even_after_the_old_file_goes(app, camp):
    def film(name, colours):
        a = _clip(camp, name, duration_s=2.0, width=320, height=180)
        src = [x for c in colours for x in ("-f", "lavfi", "-i", f"color={c}:s=320x180:r=10:d=1")]
        subprocess.run(["ffmpeg", "-v", "error", "-y", *src, "-filter_complex", "concat=n=2", a["path"]], check=True)
        return a

    a, b = film("a.mp4", ["red", "blue"]), film("b.mp4", ["blue", "lime"])
    n = _sent(a["id"], "Wrong colour", 0.5, 0.5, 0.5)
    notes.answer(n["id"], "It is green now", b["id"], 2.0)  # the very end still gives a frame
    Path(a["path"]).unlink()

    def middle(which):
        r = app.http.get(f"{API}/notes/{n['id']}/frame/{which}", headers=AUTH)
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", "-", "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt",
                              "rgb24", "-"], input=r.content, capture_output=True, check=True).stdout  # fmt: skip
        return max(range(3), key=lambda i: raw[i])

    assert (middle("before"), middle("after")) == (0, 1)
    left = list((paths.campaign_dir(camp["id"]) / "notes").iterdir())
    assert len(left) == 2, "no temporary files stay behind"
    _reopened(n["id"])
    notes.answer(n["id"], "Still green, checked again", b["id"], 1.5)
    left = list((paths.campaign_dir(camp["id"]) / "notes").iterdir())
    assert len(left) == 2 and middle("after") == 1, "the earlier answer's picture goes"
    assert app.http.get(f"{API}/notes/{n['id']}/frame/before").status_code == 401

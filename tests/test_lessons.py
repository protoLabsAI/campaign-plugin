"""Earlier notes (#81): what the operator said before is there for the next asset."""

from __future__ import annotations

import campaign
import pytest
from campaign import deps, lessons, notes, paths, store
from test_open_link import AUTH, GatedApp

URL = "/api/plugins/campaign/earlier-notes"


@pytest.fixture
def tools(registry, monkeypatch):
    monkeypatch.setattr(deps, "ffmpeg", lambda *a, **k: None)  # the files are fake
    campaign.register(registry)
    registry.http = GatedApp(registry).client
    return registry


def _asset(c, kind="clip", name="a", **kw):
    p = paths.campaign_dir(c["id"], c["name"]) / f"{name}.bin"
    p.write_bytes(b"x" * 100)
    return store.add_asset(c["id"], kind, name, path=str(p), status="rendered", **kw)


def _sent(asset_id, text):
    """A note the agent already has, without sending the asset back."""
    return notes._set(notes.add(asset_id, text)["id"], ("draft",), state="open")


def _said(asset, text, did="moved it out of the way"):
    return notes.answer(_sent(asset["id"], text)["id"], did)


def _add(tools, c, kind="clip", **kw):
    return tools.tool("campaign_asset_add").invoke({"campaign_id": c["id"], "kind": kind, "title": "next", **kw})


def test_the_next_asset_starts_with_what_was_said_in_any_campaign(tools):
    old, new = store.create_campaign("Old"), store.create_campaign("New")
    assert "earlier notes" not in _add(tools, new)
    a = _asset(old)
    _sent(a["id"], "still open, nothing learned yet")
    n = _said(a, "The cursor\njumps", "It now moves in a straight line")
    out = _add(tools, new)
    assert f"- n{n['id']}: The cursor jumps → It now moves in a straight line" in out and "still open" not in out
    planned = store.list_assets(new["id"])[-1]
    detail = tools.tool("campaign_asset")
    assert "The cursor jumps" in detail.invoke({"asset_id": planned["id"]})
    assert "earlier notes" not in detail.invoke({"asset_id": _asset(new, name="made")["id"]})
    assert "The cursor jumps" not in _add(tools, new, kind="still")


def test_a_rejected_asset_counts_once_it_was_replaced():
    c = store.create_campaign("Launch")
    a = _asset(c)
    store.review(a["id"], "reject", "Too slow to start")
    assert lessons.listing() == []
    b = _asset(c, name="b")
    store.update_asset(a["id"], status="superseded", superseded_by=[b["id"]])
    (e,) = lessons.listing()
    assert (e["key"], e["said"], e["approved"]) == (f"a{a['id']}", "Too slow to start", False)
    store.update_asset(b["id"], status="ready_for_review")
    store.review(b["id"], "approve")
    assert lessons.listing()[0]["approved"]


def test_a_repeat_is_counted_and_shown_first(tools):
    c = store.create_campaign("Launch")
    a = _asset(c)
    first, other = _said(a, "The message covers the card"), _said(a, "Logo is soft")
    again, third = _sent(a["id"], "Message hides the card again"), _sent(a["id"], "And again")
    answer = tools.tool("campaign_note_answer")
    for bad in ("n999", "first", f"n{again['id']}", f"n{third['id']}"):
        said = answer.invoke({"note_id": again["id"], "did": "moved to the corner", "same_as": bad})
        assert said.startswith("Not answered"), bad
    assert notes.get(again["id"])["state"] == "open"  # a bad id leaves the note as it was
    out = answer.invoke({"note_id": again["id"], "did": "moved to the corner", "same_as": f"n{first['id']}"})
    assert "said this 2 times" in out
    # naming the repeat, not the original, still counts on the original
    out = answer.invoke({"note_id": third["id"], "did": "moved to the corner", "same_as": f"n{again['id']}"})
    assert "said this 3 times" in out
    keys = [(e["key"], e["times"]) for e in lessons.relevant("clip")]
    assert keys == [(f"n{first['id']}", 3), (f"n{other['id']}", 1)]


def test_same_kind_and_channel_come_first_and_the_list_stays_short():
    c = store.create_campaign("Launch")
    lane = store.upsert_lane(c["id"], "LinkedIn")
    _said(_asset(c, "montage", "m"), "about a montage")
    _said(_asset(c, name="l", lane_id=lane["id"]), "about LinkedIn")
    _said(_asset(c, name="p"), "about a clip")
    assert [e["said"] for e in lessons.relevant("clip", "linkedin")] == [
        "about LinkedIn",
        "about a clip",
        "about a montage",
    ]
    a = _asset(c, name="many")
    for _ in range(12):
        _said(a, "long " * 190, "fixed " * 160)
    out = lessons.brief("clip")
    assert out.count("\n") == lessons.SHOWN and len(out) < 2200


def test_only_the_operator_turns_one_off(tools):
    c = store.create_campaign("Launch")
    a = _asset(c)
    n = _said(a, "No music")
    url = f"{URL}/n{n['id']}"
    assert tools.http.post(url, json={"off": True}).status_code == 401
    assert tools.http.post(f"{URL}/n999", json={"off": True}, headers=AUTH).status_code == 404
    assert tools.http.post(url, json={"off": True}, headers=AUTH).json()["note"]["off"] is True
    assert "No music" not in _add(tools, c)
    assert [e["off"] for e in tools.http.get(URL, headers=AUTH).json()["notes"]] == [True]
    # a repeat of one that is off doesn't bring it back; the operator does
    r = _sent(a["id"], "No music please")
    lessons.mark_same(r["id"], lessons.check_same(r["id"], f"n{n['id']}"))
    notes.answer(r["id"], "took the music out")
    assert lessons.relevant("clip") == []
    tools.http.post(url, json={"off": False}, headers=AUTH)
    assert lessons.relevant("clip")[0]["times"] == 2

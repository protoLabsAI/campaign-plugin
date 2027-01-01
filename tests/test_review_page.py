"""The gallery's review screen (#80), driven in a real Chromium against the plugin's real routes."""

from __future__ import annotations

import subprocess

import pytest
from campaign import lessons, notes, paths, store
from conftest import have_chromium, have_ffmpeg
from test_integration import host_with_gallery  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (have_chromium() and have_ffmpeg()), reason="needs Chromium and ffmpeg"),
]


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        pg = browser.new_page(viewport={"width": 1300, "height": 800})
        pg.set_default_timeout(8000)
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        yield pg
        browser.close()
        assert errors == []


def _film(c, name, colour="teal", size="640x360", **kw):
    p = paths.campaign_dir(c["id"], c["name"]) / f"{name}.webm"
    w, h = map(int, size.split("x"))
    src = f"testsrc2=s={size}:r=10:d=6" if colour == "test" else f"color={colour}:s={size}:r=10:d=6"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            src,
            "-c:v",
            "libvpx",
            "-deadline",
            "realtime",
            "-cpu-used",
            "8",
            str(p),
        ],
        check=True,
    )
    a = store.add_asset(c["id"], "clip", name, path=str(p), status="rendered", width=w, height=h, duration_s=6.0, **kw)
    return store.update_asset(a["id"], status="ready_for_review")


def _card(page, asset):
    return page.locator(f'.card[data-id="{asset["id"]}"]')


def _open(page, host, asset):
    page.goto(host["url"] + "/plugins/campaign/view")
    _card(page, asset).get_by_role("button", name="Review…", exact=True).click()
    page.locator(".rv-media video, .rv-media img, .rv-copy").wait_for()


def _seek(page, t):
    page.evaluate(
        "t => { const r = document.querySelector('.rv input[type=range]'); r.value = t;"
        " r.dispatchEvent(new Event('input', { bubbles: true })); }",
        t,
    )


def _pin(page, x, y):
    page.get_by_role("button", name="Add note").click()
    box = page.locator(".rv-media").bounding_box()
    page.mouse.click(box["x"] + box["width"] * x, box["y"] + box["height"] * y)


def _save(page, text):
    page.get_by_role("textbox", name="Note").fill(text)
    page.keyboard.press("ControlOrMeta+Enter")
    page.locator(".rv-editor").wait_for(state="detached")


def test_notes_wait_as_drafts_then_go_back_together(host_with_gallery, page):  # noqa: F811
    c = store.create_campaign("Launch")
    a = _film(c, "a", "test")
    _open(page, host_with_gallery, a)
    page.locator(".rv-media").click()  # a click plays, another pauses
    page.wait_for_function("document.querySelector('.rv video').currentTime > 0.3")
    page.locator(".rv-media").click()
    assert page.evaluate("document.querySelector('.rv video').paused")
    _seek(page, 4)
    _pin(page, 0.25, 0.75)
    _save(page, "The cursor <b>jumps</b>")
    (n,) = notes.listing(c["id"], drafts=True)
    assert (n["state"], n["at_s"]) == ("draft", 4.0) and abs(n["x"] - 0.25) < 0.01 and abs(n["y"] - 0.75) < 0.01
    assert n["before_path"] and page.locator(".rv-note b").count() == 0, "the note's text is never markup"

    page.keyboard.press("n")  # by keyboard: no spot, the whole clip
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Whole clip", exact=True).click()
    _save(page, "Too slow")
    page.keyboard.press("n")  # by keyboard: a spot, moved one step up from the middle
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    _save(page, "Logo is soft")
    got = {n["text"]: (n["at_s"], n["x"], n["y"]) for n in notes.listing(c["id"], drafts=True)}
    assert got["Too slow"] == (None, None, None) and got["Logo is soft"] == (4.0, 0.5, 0.45)

    page.get_by_role("button", name="Close", exact=True).click()
    line = _card(page, a).get_by_role("button", name="3 notes not sent yet")
    line.wait_for()
    assert store.get_asset(a["id"])["status"] == "ready_for_review" and notes.listing(c["id"]) == []

    _card(page, a).get_by_role("button", name="Approve").click()  # the card asks about them too
    page.get_by_role("button", name="Keep reviewing").click()
    page.locator(".rv-note", has_text="Too slow").click()
    page.get_by_role("button", name="Delete").click()
    page.get_by_role("button", name="Send 2 notes back").click()
    _card(page, a).get_by_role("button", name="2 notes sent").wait_for()
    assert store.get_asset(a["id"])["status"] == "rejected"
    assert {n["state"] for n in notes.listing(c["id"])} == {"open"}


def test_answers_are_compared_then_accepted_or_reopened(host_with_gallery, page):  # noqa: F811
    c = store.create_campaign("Launch")
    a = _film(c, "a", "red")
    first, second = notes.add(a["id"], "Wrong colour", 1, 0.5, 0.5), notes.add(a["id"], "Ends too soon", 5)
    notes.send(a["id"])
    b = store.update_asset(_film(c, "b", "green")["id"], title="b2")
    notes.answer(first["id"], "It is green now", b["id"], 2)
    notes.answer(second["id"], "Held the last frame", b["id"], 5)
    _open(page, host_with_gallery, b)
    page.locator(".rv-pair img[src^=blob]").nth(1).wait_for()
    assert page.locator(".rv-time").inner_text() == "0:02", "it opens at the answer"
    page.get_by_role("button", name="Before, larger").click()
    page.keyboard.press("Escape")
    assert page.locator(".rv-over").count() == 0 and page.locator(".rv").count() == 1
    page.get_by_role("button", name="Looks right").click()
    page.get_by_text("Note 2 of 2").wait_for()
    page.get_by_role("button", name="Reopen", exact=True).click()
    page.get_by_role("textbox", name="What's still not right?").fill("Half a second more")
    page.get_by_role("button", name="Reopen note").click()
    page.get_by_role("button", name="Send 1 note back").wait_for()
    assert notes.get(first["id"])["state"] == "accepted" and notes.get(second["id"])["state"] == "draft"
    page.get_by_role("button", name="Looks right").click()  # changed their mind
    page.get_by_text("All notes look right.").wait_for()
    page.locator(".rv").get_by_role("button", name="Approve", exact=True).click()
    _card(page, b).locator(".st.approved").wait_for()

    page.get_by_role("button", name="Earlier notes").click()
    page.get_by_role("button", name="Turn off").first.click()
    page.get_by_role("button", name="Turn on").wait_for()
    assert [e["off"] for e in lessons.listing()].count(True) == 1


def test_typed_words_are_never_lost_without_asking(host_with_gallery, page):  # noqa: F811
    c = store.create_campaign("Launch")
    a = _film(c, "a")
    _open(page, host_with_gallery, a)
    _pin(page, 0.5, 0.5)
    page.keyboard.type("Half a thought")
    page.get_by_role("button", name="Close", exact=True).click()
    page.get_by_role("button", name="Keep it").click()
    _card(page, a).get_by_role("button", name="1 note not sent yet").wait_for()

    _card(page, a).get_by_role("button", name="Review…").click()
    page.route("**/notes", lambda r: r.abort() if r.request.method == "POST" else r.continue_())
    _pin(page, 0.2, 0.2)
    page.keyboard.type("This one fails")
    page.keyboard.press("ControlOrMeta+Enter")
    page.get_by_role("alert").filter(has_text="Couldn't save the note").wait_for()
    assert page.get_by_role("textbox", name="Note").input_value() == "This one fails"
    page.unroute("**/notes")
    page.keyboard.press("ControlOrMeta+Enter")
    page.locator(".rv-note", has_text="This one fails").wait_for()


@pytest.mark.parametrize("size", ["640x360", "360x640"])
def test_it_fits_a_phone(host_with_gallery, page, size):  # noqa: F811
    page.set_viewport_size({"width": 380, "height": 760})
    c = store.create_campaign("Launch")
    a = _film(c, "a", size=size)
    _open(page, host_with_gallery, a)
    _pin(page, 0.5, 0.2)
    media, editor = (page.locator(s).bounding_box() for s in (".rv-media", ".rv-editor"))
    pin = page.locator(".rv-pin").bounding_box()
    assert editor["y"] > pin["y"] + pin["height"], "the pin stays in sight above the editor"
    assert media["x"] >= 0 and media["x"] + media["width"] <= 380.5
    _save(page, "On a phone")
    send = page.get_by_role("button", name="Send 1 note back").bounding_box()
    assert send["height"] >= 44 and send["y"] + send["height"] <= 760
    small = page.evaluate(
        "[...document.querySelectorAll('.rv button:not(.rv-mark)')].filter(b => b.offsetParent && b.offsetHeight < 44).map(b => b.textContent)"
    )
    assert small == []
    assert page.evaluate("document.documentElement.scrollWidth") <= 380


def test_a_clip_whose_file_is_gone_can_be_sent_back(host_with_gallery, page):  # noqa: F811
    from pathlib import Path

    a = _film(store.create_campaign("Launch"), "a")
    Path(a["path"]).unlink()
    _open(page, host_with_gallery, a)
    page.get_by_text("This file can't be opened.").wait_for()
    page.get_by_role("button", name="Add note").click()
    _save(page, "The file is gone")
    page.get_by_role("button", name="Send 1 note back").click()
    _card(page, a).locator(".st.rejected").wait_for()


def test_a_still_has_spots_but_no_time(host_with_gallery, page):  # noqa: F811
    c = store.create_campaign("Launch")
    p = paths.campaign_dir(c["id"], c["name"]) / "s.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=navy:s=400x300", "-frames:v", "1", str(p)], check=True)  # fmt: skip
    a = store.add_asset(c["id"], "still", "s", path=str(p), status="rendered", width=400, height=300)
    store.update_asset(a["id"], status="ready_for_review")
    _open(page, host_with_gallery, a)
    assert page.locator(".rv input[type=range]").count() == 0
    _pin(page, 0.1, 0.9)
    _save(page, "Too dark")
    (n,) = notes.listing(c["id"], drafts=True)
    assert n["at_s"] is None and abs(n["x"] - 0.1) < 0.02

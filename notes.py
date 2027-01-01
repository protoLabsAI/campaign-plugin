"""Notes pinned to a moment: what the operator said about a spot in a clip, and what came of it (#80).

Only the operator writes, edits, accepts, reopens or removes a note (the gated gallery routes). The
agent reads them and answers each one with what it did and the asset that has it. An open note keeps
the asset it is on from being offered again or retired by the agent, and keeps its replacement from
review.

    draft → open → answered → accepted
      ↑________________|__________|      (the operator reopens)

A draft is the operator's alone: the agent sees none of it, and nothing is held, until ``send`` opens
every draft on an asset at once and sends the asset back.

The frame a note is about is saved when the note is written, and the frame that answers it when it is
answered, so both can still be compared after a re-shoot or after retention removes the old file.
"""

from __future__ import annotations

import logging
import math
import os
import tempfile
from pathlib import Path
from typing import Any

from . import paths, store

log = logging.getLogger("protoagent.plugins.campaign")

MAX_TEXT = 1000
MAX_PER_ASSET = 50
MIN_DID = 8  # "done" doesn't say what was done
FRAME_SIDE = 1280


def _text(value: Any, what: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{what} is empty")
    if len(text) > MAX_TEXT:
        raise ValueError(f"{what} is too long (at most {MAX_TEXT} characters)")
    return text


def _share(value: Any, what: str) -> float | None:
    if value is None:
        return None
    n = float(value)
    if not (math.isfinite(n) and 0 <= n <= 1):
        raise ValueError(f"{what} is a share of the frame, from 0 to 1")
    return round(n, 4)


def _moment(asset: dict[str, Any], at_s: Any, what: str) -> float | None:
    if at_s is None:
        return None
    t, dur = float(at_s), float(asset.get("duration_s") or 0)
    if not math.isfinite(t) or t < 0:
        raise ValueError(f"{what} is seconds from the start")
    if not dur:
        raise ValueError(f"asset #{asset['id']} has no length, so a note on it has no time")
    if t > dur + 0.1:
        raise ValueError(f"{what} is {t:.2f}s, past the end of asset #{asset['id']} ({dur:.2f}s)")
    return round(min(t, dur), 3)


def _save_frame(note_id: int, asset: dict[str, Any], at_s: float | None, which: str) -> str:
    """The frame at ``at_s`` as a JPEG beside the campaign's media, or "" when it can't be made:
    a note matters more than its picture."""
    from . import deps, look, render

    try:
        src = Path(asset["path"]).resolve(strict=True)
        ff = deps.ffmpeg()
        if not ff or not paths.is_contained(src):
            return ""
        folder = paths.campaign_dir(asset["campaign_id"]) / "notes"
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(suffix=".jpg", dir=folder)
        os.close(fd)
        try:
            dur = float(asset.get("duration_s") or 0)
            # the last instant of a clip has no frame of its own: step back until there is one
            for back in (0.0, 0.25, 1.0):
                args = ["-i", str(src)]
                if at_s is not None:
                    args = ["-ss", f"{look._clamp(at_s - back, dur):.3f}", *args]
                try:
                    look._encode(render._default_runner, ff, args, look._scale(FRAME_SIDE, FRAME_SIDE), Path(tmp))
                    break
                except look.LookError:
                    if at_s is None or back == 1.0:
                        raise
            # a new name each time: an answer given again never shows the browser the old picture
            out = folder / f"{note_id}-{which}-{Path(tmp).stem}.jpg"
            os.replace(tmp, out)
        finally:
            Path(tmp).unlink(missing_ok=True)
        return str(out)
    except Exception as e:  # noqa: BLE001
        log.warning("[campaign] no %s frame for note %s: %s", which, note_id, e)
        return ""


def _drop(path: str) -> None:
    """Delete a note's picture. The note is already written, so a file that won't go is only logged."""
    try:
        if path and paths.is_contained(path):
            Path(path).unlink(missing_ok=True)
    except OSError as e:
        log.warning("[campaign] couldn't delete the note picture %s: %s", path, e)


def picture_campaign(n: dict[str, Any]) -> int:
    """The campaign whose folder holds the note's picture: a moved asset leaves its files behind."""
    return int(Path(n["before_path"]).parent.parent.name.split("-")[0])


def _asset(asset_id: int, fileless: bool = False) -> dict[str, Any]:
    """The asset, which needs a file unless it is copy (that lives in Social Studio) or ``fileless``."""
    a = store.get_asset(asset_id)
    if a is None:
        raise ValueError(f"no asset with id {asset_id}")
    if a["kind"] != "copy_ref" and not fileless and not (a.get("path") and Path(a["path"]).is_file()):
        raise ValueError(f"asset #{asset_id} has no file to look at")
    return a


def get(note_id: int) -> dict[str, Any] | None:
    rows = store._read("SELECT * FROM notes WHERE id = ?", (int(note_id),))
    return rows[0] if rows else None


def _require(note_id: int) -> dict[str, Any]:
    n = get(note_id)
    if n is None:
        raise ValueError(f"no note with id {note_id}")
    return n


def _set(note_id: int, expect: tuple[str, ...], **fields: Any) -> dict[str, Any]:
    """Write a note only if it is still in a state the caller checked: two people (or the operator
    and the agent) acting at once never overwrite each other."""
    sets = ", ".join(f"{k} = ?" for k in fields)
    with store._write() as conn:
        cur = conn.execute(
            f"UPDATE notes SET {sets}, updated = ? WHERE id = ? AND state IN ({', '.join('?' * len(expect))})",
            (*fields.values(), store._now(), int(note_id), *expect),
        )
        if not cur.rowcount:
            raise ValueError(f"note {note_id} is no longer {' or '.join(expect)}: read it again")
    return _require(note_id)


# ── the operator (gallery routes only) ───────────────────────────────────────
def add(asset_id: int, text: str, at_s: Any = None, x: Any = None, y: Any = None) -> dict[str, Any]:
    # a file can go missing while it waits for review: that can still be sent back, as a whole
    a = _asset(asset_id, fileless=at_s is None and x is None and y is None)
    if a["status"] == "planned" and a["kind"] != "copy_ref":
        raise ValueError(f"asset #{asset_id} hasn't been made yet")
    text = _text(text, "the note")
    at, px, py = _moment(a, at_s, "the note's time"), _share(x, "x"), _share(y, "y")
    if (px is None) != (py is None):
        raise ValueError("a spot needs both x and y")
    now = store._now()
    with store._write() as conn:
        n = conn.execute("SELECT count(*) FROM notes WHERE asset_id = ?", (a["id"],)).fetchone()[0]
        if n >= MAX_PER_ASSET:
            raise ValueError(f"asset #{asset_id} has {n} notes already")
        nid = conn.execute(
            "INSERT INTO notes (campaign_id, asset_id, created, updated, at_s, x, y, text, state)"
            " VALUES (?,?,?,?,?,?,?,?,'draft')",
            (a["campaign_id"], a["id"], now, now, at, px, py, text),
        ).lastrowid
    if frame := _save_frame(nid, a, at, "before"):
        _set(nid, ("draft", "open", "answered", "accepted"), before_path=frame)
    return _require(nid)


def edit(note_id: int, text: str) -> dict[str, Any]:
    if _require(note_id)["answer"]:
        raise ValueError("this note has an answer: reopen it to say what is still wrong")
    return _set(note_id, ("draft",), text=_text(text, "the note"))


def accept(note_id: int) -> dict[str, Any]:
    if not _require(note_id)["answer"]:
        raise ValueError("only an answered note can be accepted")
    return _set(note_id, ("answered", "draft"), state="accepted")


def reopen(note_id: int, text: str = "") -> dict[str, Any]:
    """Back to a draft, to be sent again. What was said and done stays readable; ``text`` adds what
    is still wrong."""
    n = _require(note_id)
    more = f"{n['text']}\n{_text(text, 'the note')}" if text.strip() else n["text"]
    return _set(note_id, ("answered", "accepted"), state="draft", text=_text(more, "the note"))


# The asset a note is about now: the one that answers it, since that is the one the operator judges.
_ABOUT = "CASE WHEN answer_asset_id THEN answer_asset_id ELSE asset_id END"


def about(n: dict[str, Any]) -> int:
    return int(n["answer_asset_id"] or n["asset_id"])


def send(asset_id: int) -> tuple[dict[str, Any], int]:
    """Give the agent every draft on an asset and send the asset back, in one step: ``(asset, sent)``."""
    now = store._now()
    with store._write() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (int(asset_id),)).fetchone()
        if row is None:
            raise ValueError(f"no asset with id {asset_id}")
        if store.is_retired(store._row(row)):
            raise ValueError(f"asset #{asset_id} was replaced: put the notes on the one that replaced it")
        sent = conn.execute(
            f"UPDATE notes SET state = 'open', updated = ? WHERE state = 'draft' AND {_ABOUT} = ?", (now, int(asset_id))
        ).rowcount
        if not sent:
            raise ValueError("there are no notes to send")
        conn.execute(
            "UPDATE assets SET status = 'rejected', review_note = '', reviewed_at = ?, updated = ? WHERE id = ?",
            (now, now, int(asset_id)),
        )
    return store.get_asset(asset_id), sent  # type: ignore[return-value]


def remove(note_id: int) -> None:
    n = _require(note_id)
    with store._write() as conn:
        if not conn.execute("DELETE FROM notes WHERE id = ? AND state = 'draft' AND answer = ''", (n["id"],)).rowcount:
            raise ValueError("only a note that hasn't been sent can be removed")
    _drop(n["before_path"])
    _drop(n["after_path"])


# ── the agent ────────────────────────────────────────────────────────────────
def answer(note_id: int, did: str, asset_id: int = 0, at_s: Any = None) -> dict[str, Any]:
    """What was done about an open note. ``asset_id`` is the asset that has the change; without one
    the answer says why nothing was changed."""
    n = _require(note_id)
    did = _text(did, "the answer")
    if len(did) < MIN_DID:
        raise ValueError("say what you did, or why you didn't, in a sentence the operator can check")
    # a reopened note that is declined stays with the asset it was reopened on, and that frame
    on, at, after = n["answer_asset_id"], n["answer_at_s"], n["after_path"]
    if asset_id:
        a = _asset(asset_id)
        if a["campaign_id"] != n["campaign_id"]:
            raise ValueError(f"asset #{asset_id} is in another campaign")
        if a["status"] in ("superseded", "rejected") and a["id"] not in (n["asset_id"], n["answer_asset_id"]):
            raise ValueError(f"asset #{asset_id} is {a['status']}: answer with the one that replaces it")
        if at_s is None and n["at_s"] is not None and a.get("duration_s"):
            raise ValueError(f"say where in asset #{asset_id} the change can be seen: at=<seconds>")
        on, at = a["id"], _moment(a, at_s, "at")
        after = _save_frame(n["id"], a, at, "after")
    try:
        out = _set(n["id"], ("open",), state="answered", answer=did, answered_at=store._now(),
                   answer_asset_id=on, answer_at_s=at, after_path=after)  # fmt: skip
    except ValueError:
        if after != n["after_path"]:
            _drop(after)
        raise
    if after != n["after_path"]:
        _drop(n["after_path"])  # the picture of an earlier answer, before it was reopened
    return out


def listing(campaign_id: int = 0, asset_id: int = 0, state: str = "", drafts: bool = False) -> list[dict[str, Any]]:
    """Notes on an asset and the ones it answers, or a whole campaign's, in playing order. Drafts are
    left out unless ``drafts``: only the operator's routes may ask for them."""
    where, args = ["1 = 1" if drafts else "state != 'draft'"], []
    if campaign_id:
        where.append("campaign_id = ?")
        args.append(int(campaign_id))
    if asset_id:
        where.append("(asset_id = ? OR answer_asset_id = ?)")
        args += [int(asset_id)] * 2
    if state:
        where.append("state = ?")
        args.append(state)
    sql = f"SELECT * FROM notes WHERE {' AND '.join(where)} ORDER BY asset_id, at_s IS NOT NULL, at_s, id"
    return store._read(sql, tuple(args))


def counts(campaign_id: int) -> dict[int, dict[str, int]]:
    """``{asset id: {"draft": n, "open": n, "answered": n}}``, each on the asset the note is about now."""
    out: dict[int, dict[str, int]] = {}
    for r in store._read(
        f"SELECT {_ABOUT} AS about, state, count(*) AS n FROM notes WHERE campaign_id = ? AND state != 'accepted'"
        " GROUP BY about, state",
        (int(campaign_id),),
    ):
        out.setdefault(r["about"], {"draft": 0, "open": 0, "answered": 0})[r["state"]] = r["n"]
    return out


def clock(t: float) -> str:
    tenths = round(t * 10)
    return f"{tenths // 600}:{tenths % 600 / 10:04.1f}"


def line(n: dict[str, Any], asset: dict[str, Any] | None = None) -> str:
    """One note as the agent reads it."""
    where = f"#{n['asset_id']}" + (f" at {clock(n['at_s'])} ({n['at_s']:.2f}s)" if n["at_s"] is not None else "")
    if n["x"] is not None:
        spot = f"{n['x']:.0%} across, {n['y']:.0%} down"
        if asset and asset.get("width"):
            spot += f" (px {round(n['x'] * asset['width'])}, {round(n['y'] * asset['height'])})"
        where += f", {spot}"
    out = f"- note {n['id']} [{n['state']}] on {where}: {n['text']}"
    if n["answer"]:
        by = f" → #{n['answer_asset_id']}" if n["answer_asset_id"] else ""
        out += f"\n    {'answered' if n['state'] != 'open' else 'REOPENED, earlier answer'}{by}: {n['answer']}"
    return out

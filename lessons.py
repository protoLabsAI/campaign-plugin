"""Earlier notes: what the operator said about past assets and what fixed it, for the next one (#81).

Nothing here is written by hand. An example is an answered note (notes.py), or a review note on an
asset that has a replacement. The agent can say that a note makes the same point as an earlier one, and
the repeats are counted together. The operator can turn one off. Only a few short ones are ever shown.
"""

from __future__ import annotations

import re
from typing import Any

from . import store

SHOWN = 5
MAX_SAID, MAX_DID = 200, 160
# A note on a moving picture (pace, cursor, timing) says little about a still one, and the reverse.
FAMILIES = ({"clip", "montage", "gif"}, {"still", "card"})


def _short(text: str, n: int) -> str:
    one = " ".join(text.split())
    return one if len(one) <= n else one[: n - 1].rstrip() + "…"


def _marks() -> dict[str, dict[str, Any]]:
    return {r["key"]: r for r in store._read("SELECT * FROM earlier_notes")}


def _root(key: str, marks: dict[str, dict[str, Any]]) -> str:
    seen = set()
    while key not in seen and (up := (marks.get(key) or {}).get("same_as")):
        seen.add(key)
        key = up
    return key


def _examples() -> list[dict[str, Any]]:
    out = []
    for r in store._read(
        "SELECT n.id, n.text, n.answer, n.answered_at, n.state, a.kind, l.name AS lane, b.status AS fix"
        " FROM notes n JOIN assets a ON a.id = n.asset_id LEFT JOIN lanes l ON l.id = a.lane_id"
        " LEFT JOIN assets b ON b.id = n.answer_asset_id WHERE n.state IN ('answered', 'accepted')"
    ):
        out.append({"key": f"n{r['id']}", "said": r["text"], "did": r["answer"], "when": r["answered_at"],
                    "kind": r["kind"], "lane": r["lane"] or "",
                    "approved": r["state"] == "accepted" or r["fix"] == "approved"})  # fmt: skip
    status = None
    for a in store._read(
        "SELECT a.*, l.name AS lane FROM assets a LEFT JOIN lanes l ON l.id = a.lane_id"
        " WHERE a.review_note != '' AND a.superseded_by NOT IN ('', '[]')"
    ):
        if status is None:
            status = {r["id"]: r["status"] for r in store._read("SELECT id, status FROM assets")}
        by = [i for i in a["superseded_by"] if i in status]
        if by:
            out.append({"key": f"a{a['id']}", "said": a["review_note"], "when": a["reviewed_at"],
                        "did": "made again as " + ", ".join(f"#{i}" for i in by),
                        "kind": a["kind"], "lane": a["lane"] or "",
                        "approved": any(status[i] == "approved" for i in by)})  # fmt: skip
    return out


def listing() -> list[dict[str, Any]]:
    """Every example, repeats folded into one: its newest wording, how often it was said, on or off."""
    marks, groups = _marks(), {}
    for e in _examples():
        groups.setdefault(_root(e["key"], marks), []).append(e)
    out = []
    for key, es in groups.items():
        es.sort(key=lambda e: (e["when"], int(e["key"][1:])))
        out.append({
            **es[-1], "key": key, "times": len(es), "approved": any(e["approved"] for e in es),
            "off": bool((marks.get(key) or {}).get("off")),
            "kinds": {e["kind"] for e in es}, "lanes": {e["lane"].casefold() for e in es if e["lane"]},
        })  # fmt: skip
    return sorted(out, key=lambda e: e["when"], reverse=True)


def relevant(kind: str, lane: str = "", limit: int = SHOWN) -> list[dict[str, Any]]:
    """The few that fit an asset: same kind and channel first, then repeated, approved, newest."""
    family = next((f for f in FAMILIES if kind in f), set())
    fit = [e for e in listing() if not e["off"] and e["kinds"] & family]  # newest first; sort is stable
    fit.sort(key=lambda e: (kind not in e["kinds"], lane.casefold() not in e["lanes"], -e["times"], not e["approved"]))
    return fit[:limit]


def brief(kind: str, lane: str = "") -> str:
    """Those few as the agent reads them, or ""."""
    rows = []
    for e in relevant(kind, lane):
        said = f", said {e['times']} times" if e["times"] > 1 else ""
        ok = ", approved" if e["approved"] else ""
        rows.append(f"- {e['key']}{said}{ok}: {_short(e['said'], MAX_SAID)} → {_short(e['did'], MAX_DID)}")
    if not rows:
        return ""
    return "The operator's earlier notes on work like this (what they said → what was done):\n" + "\n".join(rows)


def _key(value: Any) -> str:
    key = str(value or "").strip().lower()
    if not re.fullmatch(r"[na][1-9]\d{0,17}", key):
        raise ValueError(f"{value!r} isn't an earlier note: use its id as listed, like n12 or a7")
    return key


def check_same(note_id: int, same_as: Any) -> str:
    """The earlier example ``same_as`` names, or why note ``note_id`` can't be a repeat of it."""
    root = _root(_key(same_as), _marks())
    if root == f"n{int(note_id)}":
        raise ValueError("a note can't be a repeat of itself")
    if root not in {e["key"] for e in listing()}:
        raise ValueError(f"there is no earlier note {same_as}")
    return root


def _mark(key: str, column: str, value: Any) -> None:
    with store._write() as conn:
        conn.execute(
            f"INSERT INTO earlier_notes (key, {column}) VALUES (?, ?)"
            f" ON CONFLICT(key) DO UPDATE SET {column} = excluded.{column}",
            (key, value),
        )


def mark_same(note_id: int, root: str) -> int:
    """Count a note as a repeat of ``root`` (from check_same). Returns how often it has been said."""
    _mark(f"n{int(note_id)}", "same_as", root)
    return next((e["times"] for e in listing() if e["key"] == root), 1)


def turn(key: Any, off: bool) -> dict[str, Any]:
    """OPERATOR-only (the gated route): stop showing an example to the agent, or show it again."""
    root = _root(_key(key), _marks())
    if root not in {e["key"] for e in listing()}:
        raise ValueError(f"there is no earlier note {key}")
    _mark(root, "off", int(bool(off)))
    return next(e for e in listing() if e["key"] == root)

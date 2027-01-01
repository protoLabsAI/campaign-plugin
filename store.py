"""The campaign plan — campaigns, lanes, assets, milestones, decisions, shot scripts.

One SQLite file under the plugin data dir (per instance). Host-free: stdlib + ``limits``.

Asset statuses move forward through production::

    planned → scripted → captured → rendered → ready_for_review → approved | rejected
                                                                     (any of them) → superseded

The agent may move an asset anywhere up to ``ready_for_review`` (and back, to rework a
rejected one). ``approved`` / ``rejected`` are set ONLY through :func:`review`, which only
the operator-gated gallery route calls — there is no agent tool that approves.

``superseded`` retires a take a retake replaced: it leaves the review queue and the counts
without being approved or rejected, and records ``superseded_by`` (the replacement asset
ids). The agent may supersede any asset that isn't APPROVED; only the operator (the gallery
review route, decision ``supersede``) can retire an approved one.

SQLite discipline (the shop's plugin-storage rules): a connection per call, never shared
across threads; ``busy_timeout`` BEFORE ``journal_mode=WAL``; a process lock around
writes; additive ``ALTER TABLE`` migrations on connect.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import limits
from . import must_have as musts
from .paths import data_dir

DB_NAME = "campaign.db"

CAMPAIGN_STATUSES = ("draft", "active", "launched", "done", "paused", "archived")
ASSET_KINDS = ("clip", "gif", "still", "card", "copy_ref", "montage")
ASSET_STATUSES = (
    "planned",
    "scripted",
    "captured",
    "rendered",
    "ready_for_review",
    "approved",
    "rejected",
    "superseded",
)
# What the agent may set: production statuses + superseded. Never approved / rejected.
AGENT_ASSET_STATUSES = (*ASSET_STATUSES[:5], "superseded")
# Statuses that are out of play: not in the review queue, not in progress counts.
RETIRED_STATUSES = ("superseded",)
OWNERS = ("agent", "operator")
MILESTONE_STATUSES = ("todo", "doing", "done", "dropped")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created       TEXT NOT NULL,
    updated       TEXT NOT NULL,
    name          TEXT NOT NULL,
    product       TEXT NOT NULL DEFAULT '',
    goal          TEXT NOT NULL DEFAULT '',
    target_metric TEXT NOT NULL DEFAULT '',
    launch_window TEXT NOT NULL DEFAULT '',
    target_url    TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'draft',
    goal_math     TEXT NOT NULL DEFAULT '',
    assumptions   TEXT NOT NULL DEFAULT '',
    channel_plan  TEXT NOT NULL DEFAULT '',
    do_not        TEXT NOT NULL DEFAULT '',
    notes         TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS lanes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id   INTEGER NOT NULL,
    created       TEXT NOT NULL,
    updated       TEXT NOT NULL,
    name          TEXT NOT NULL,
    pitch         TEXT NOT NULL DEFAULT '',
    audience      TEXT NOT NULL DEFAULT '',
    hero_asset_id INTEGER NOT NULL DEFAULT 0,
    UNIQUE(campaign_id, name)
);
CREATE TABLE IF NOT EXISTS assets (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id   INTEGER NOT NULL,
    lane_id       INTEGER NOT NULL DEFAULT 0,
    created       TEXT NOT NULL,
    updated       TEXT NOT NULL,
    kind          TEXT NOT NULL,
    title         TEXT NOT NULL DEFAULT '',
    spec          TEXT NOT NULL DEFAULT '',
    owner         TEXT NOT NULL DEFAULT 'agent',
    status        TEXT NOT NULL DEFAULT 'planned',
    path          TEXT NOT NULL DEFAULT '',
    size_bytes    INTEGER NOT NULL DEFAULT 0,
    width         INTEGER NOT NULL DEFAULT 0,
    height        INTEGER NOT NULL DEFAULT 0,
    duration_s    REAL NOT NULL DEFAULT 0,
    limit_id      TEXT NOT NULL DEFAULT '',
    parent_id     INTEGER NOT NULL DEFAULT 0,
    script_id     INTEGER NOT NULL DEFAULT 0,
    meta          TEXT NOT NULL DEFAULT '{}',
    notes         TEXT NOT NULL DEFAULT '',
    review_note   TEXT NOT NULL DEFAULT '',
    reviewed_at   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_assets_campaign ON assets(campaign_id);
CREATE TABLE IF NOT EXISTS milestones (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id   INTEGER NOT NULL,
    created       TEXT NOT NULL,
    updated       TEXT NOT NULL,
    date          TEXT NOT NULL DEFAULT '',
    title         TEXT NOT NULL,
    workstream    TEXT NOT NULL DEFAULT '',
    owner         TEXT NOT NULL DEFAULT 'agent',
    status        TEXT NOT NULL DEFAULT 'todo',
    notes         TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS decisions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id    INTEGER NOT NULL,
    created        TEXT NOT NULL,
    updated        TEXT NOT NULL,
    question       TEXT NOT NULL,
    options        TEXT NOT NULL DEFAULT '[]',
    recommendation TEXT NOT NULL DEFAULT '',
    answer         TEXT NOT NULL DEFAULT '',
    answered_at    TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS archive_queue (
    asset_id      INTEGER PRIMARY KEY,
    campaign_id   INTEGER NOT NULL DEFAULT 0,
    queued_at     TEXT NOT NULL,
    stage         TEXT NOT NULL DEFAULT 'upload',
    attempts      INTEGER NOT NULL DEFAULT 0,
    next_at       TEXT NOT NULL DEFAULT '',
    last_error    TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS scripts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id   INTEGER NOT NULL,
    created       TEXT NOT NULL,
    updated       TEXT NOT NULL,
    name          TEXT NOT NULL,
    body          TEXT NOT NULL,
    UNIQUE(campaign_id, name)
);
CREATE TABLE IF NOT EXISTS notes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id     INTEGER NOT NULL,
    asset_id        INTEGER NOT NULL,
    created         TEXT NOT NULL,
    updated         TEXT NOT NULL,
    at_s            REAL,
    x               REAL,
    y               REAL,
    text            TEXT NOT NULL,
    state           TEXT NOT NULL DEFAULT 'draft',
    answer          TEXT NOT NULL DEFAULT '',
    answered_at     TEXT NOT NULL DEFAULT '',
    answer_asset_id INTEGER NOT NULL DEFAULT 0,
    answer_at_s     REAL,
    before_path     TEXT NOT NULL DEFAULT '',
    after_path      TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS earlier_notes (
    key      TEXT PRIMARY KEY,
    same_as  TEXT NOT NULL DEFAULT '',
    off      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_notes_asset ON notes(asset_id);
CREATE INDEX IF NOT EXISTS idx_notes_campaign ON notes(campaign_id);
"""

# table → {column: decl} for columns added after v0.1.0. Applied on connect so an upgrade
# never strands an operator's existing plan. ``status`` is plain TEXT (no CHECK constraint),
# so a new status value needs no migration — old rows keep theirs.
_ADDED_COLUMNS: dict[str, dict[str, str]] = {
    "assets": {
        "superseded_by": "TEXT NOT NULL DEFAULT '[]'",  # v0.3.3
        "must_have": "TEXT NOT NULL DEFAULT '[]'",  # v0.12.0 — see must_have.py
    },
    "campaigns": {
        "archived_from": "TEXT NOT NULL DEFAULT ''",  # v0.5.0 — the status an un-archive restores
        "archive_slug": "TEXT NOT NULL DEFAULT ''",  # v0.5.0 — pinned at first archive: the release tag + catalog name
    },
}

_WRITE_LOCK = threading.Lock()


def db_path() -> Path:
    return data_dir() / DB_NAME


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")  # BEFORE the WAL switch — that takes locks too
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(_SCHEMA)
    for table, cols in _ADDED_COLUMNS.items():
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in cols.items():
            if name not in have:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                except sqlite3.OperationalError as e:
                    # another connection added it since we looked: that's the column we wanted
                    if "duplicate column name" not in str(e):
                        raise
    return conn


@contextmanager
def _write():
    with _WRITE_LOCK:
        conn = connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()


def _read(sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    conn = connect()
    try:
        return [_row(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for key, default in (("options", []), ("meta", {}), ("superseded_by", []), ("must_have", [])):
        if key in d:
            try:
                d[key] = json.loads(d[key] or json.dumps(default))
            except json.JSONDecodeError:
                d[key] = default
    if "spec" in d and isinstance(d["spec"], str) and d["spec"].startswith(("{", "[")):
        try:
            d["spec"] = json.loads(d["spec"])
        except json.JSONDecodeError:
            pass
    if "body" in d and isinstance(d.get("body"), str):
        try:
            d["body"] = json.loads(d["body"])
        except json.JSONDecodeError:
            pass
    return d


def _choice(value: str, allowed: tuple[str, ...], what: str) -> str:
    v = (value or "").strip().lower()
    if v not in allowed:
        raise ValueError(f"{what} must be one of {', '.join(allowed)} — got {value!r}")
    return v


def _spec_text(spec: Any) -> str:
    if isinstance(spec, (dict, list)):
        return json.dumps(spec)
    return str(spec or "")


# ── campaigns ────────────────────────────────────────────────────────────────
CAMPAIGN_FIELDS = (
    "name",
    "product",
    "goal",
    "target_metric",
    "launch_window",
    "target_url",
    "status",
    "goal_math",
    "assumptions",
    "channel_plan",
    "do_not",
    "notes",
)


def create_campaign(name: str, **fields: Any) -> dict[str, Any]:
    if not (name or "").strip():
        raise ValueError("a campaign needs a name")
    data = {k: str(fields.get(k) or "") for k in CAMPAIGN_FIELDS if k != "name"}
    data["status"] = _choice(data.get("status") or "draft", CAMPAIGN_STATUSES, "status")
    now = _now()
    cols = ["created", "updated", "name", *data.keys()]
    with _write() as conn:
        cur = conn.execute(
            f"INSERT INTO campaigns ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            (now, now, name.strip(), *data.values()),
        )
        cid = cur.lastrowid
    return get_campaign(cid)  # type: ignore[return-value]


def update_campaign(campaign_id: int, **fields: Any) -> dict[str, Any]:
    if get_campaign(campaign_id) is None:
        raise ValueError(f"no campaign with id {campaign_id}")
    changes = {k: str(v) for k, v in fields.items() if k in CAMPAIGN_FIELDS and v is not None}
    if "status" in changes:
        changes["status"] = _choice(changes["status"], CAMPAIGN_STATUSES, "status")
    if "name" in changes and not changes["name"].strip():
        raise ValueError("a campaign needs a name")
    if changes:
        sets = ", ".join(f"{k} = ?" for k in changes)
        with _write() as conn:
            conn.execute(
                f"UPDATE campaigns SET {sets}, updated = ? WHERE id = ?", (*changes.values(), _now(), int(campaign_id))
            )
    return get_campaign(campaign_id)  # type: ignore[return-value]


def get_campaign(campaign_id: int) -> dict[str, Any] | None:
    rows = _read("SELECT * FROM campaigns WHERE id = ?", (int(campaign_id),))
    return rows[0] if rows else None


def list_campaigns(include_archived: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM campaigns"
    if not include_archived:
        sql += " WHERE status != 'archived'"
    return _read(sql + " ORDER BY id DESC")


def set_archived(campaign_id: int, archived: bool = True) -> dict[str, Any]:
    """Archive a campaign (hidden from lists and the gallery picker by default) or bring it back
    to the status it had before. Its assets, files and approvals are untouched either way."""
    c = require_campaign(campaign_id)
    with _write() as conn:
        if archived and c["status"] != "archived":
            conn.execute(
                "UPDATE campaigns SET archived_from = ?, status = 'archived', updated = ? WHERE id = ?",
                (c["status"], _now(), int(campaign_id)),
            )
        elif not archived and c["status"] == "archived":
            back = c.get("archived_from") or "paused"
            back = back if back in CAMPAIGN_STATUSES and back != "archived" else "paused"
            conn.execute(
                "UPDATE campaigns SET status = ?, archived_from = '', updated = ? WHERE id = ?",
                (back, _now(), int(campaign_id)),
            )
    return get_campaign(campaign_id)  # type: ignore[return-value]


def require_campaign(campaign_id: int) -> dict[str, Any]:
    c = get_campaign(campaign_id)
    if c is None:
        raise ValueError(f"no campaign with id {campaign_id} — campaign_list shows the ids")
    return c


# ── lanes ────────────────────────────────────────────────────────────────────
def upsert_lane(
    campaign_id: int,
    name: str,
    pitch: str | None = None,
    audience: str | None = None,
    hero_asset_id: int | None = None,
    lane_id: int = 0,
) -> dict[str, Any]:
    require_campaign(campaign_id)
    now = _now()
    with _write() as conn:
        if lane_id:
            row = conn.execute(
                "SELECT * FROM lanes WHERE id = ? AND campaign_id = ?", (lane_id, campaign_id)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM lanes WHERE campaign_id = ? AND name = ?", (campaign_id, name.strip())
            ).fetchone()
        if row is None:
            if lane_id:
                raise ValueError(f"no lane {lane_id} in campaign {campaign_id}")
            if not (name or "").strip():
                raise ValueError("a lane needs a name")
            cur = conn.execute(
                "INSERT INTO lanes (campaign_id, created, updated, name, pitch, audience, hero_asset_id)"
                " VALUES (?,?,?,?,?,?,?)",
                (campaign_id, now, now, name.strip(), pitch or "", audience or "", int(hero_asset_id or 0)),
            )
            lane_id = cur.lastrowid
        else:
            lane_id = row["id"]
            new_name = (name or row["name"]).strip()
            clash = conn.execute(
                "SELECT id FROM lanes WHERE campaign_id = ? AND name = ? AND id != ?", (campaign_id, new_name, lane_id)
            ).fetchone()
            if clash is not None:
                raise ValueError(f"campaign {campaign_id} already has a lane named {new_name!r} (lane {clash['id']})")
            conn.execute(
                "UPDATE lanes SET name = ?, pitch = ?, audience = ?, hero_asset_id = ?, updated = ? WHERE id = ?",
                (
                    new_name,
                    row["pitch"] if pitch is None else pitch,
                    row["audience"] if audience is None else audience,
                    row["hero_asset_id"] if hero_asset_id is None else int(hero_asset_id),
                    now,
                    lane_id,
                ),
            )
    return _read("SELECT * FROM lanes WHERE id = ?", (lane_id,))[0]


def lanes(campaign_id: int) -> list[dict[str, Any]]:
    return _read("SELECT * FROM lanes WHERE campaign_id = ? ORDER BY id", (int(campaign_id),))


def lane_by_id(campaign_id: int, lane_id: int) -> dict[str, Any] | None:
    """Lane ``lane_id`` — only if it belongs to ``campaign_id``."""
    rows = _read("SELECT * FROM lanes WHERE id = ? AND campaign_id = ?", (int(lane_id), int(campaign_id)))
    return rows[0] if rows else None


def lane_by_name(campaign_id: int, name: str) -> dict[str, Any] | None:
    rows = _read("SELECT * FROM lanes WHERE campaign_id = ? AND name = ?", (int(campaign_id), (name or "").strip()))
    return rows[0] if rows else None


# ── assets ───────────────────────────────────────────────────────────────────
def add_asset(
    campaign_id: int,
    kind: str,
    title: str = "",
    *,
    lane_id: int = 0,
    spec: Any = "",
    owner: str = "agent",
    status: str = "planned",
    path: str = "",
    size_bytes: int = 0,
    width: int = 0,
    height: int = 0,
    duration_s: float = 0.0,
    limit_id: str = "",
    parent_id: int = 0,
    script_id: int = 0,
    meta: dict | None = None,
    notes: str = "",
    must_have: Any = None,
) -> dict[str, Any]:
    require_campaign(campaign_id)
    lines = musts.clean(must_have)
    kind = _choice(kind, ASSET_KINDS, "kind")
    owner = _choice(owner or "agent", OWNERS, "owner")
    status = _choice(status or "planned", ASSET_STATUSES[:5], "status")
    if limit_id and limits.get(limit_id) is None:
        raise ValueError(f"unknown limit {limit_id!r} — campaign_limits lists them")
    now = _now()
    with _write() as conn:
        cur = conn.execute(
            "INSERT INTO assets (campaign_id, lane_id, created, updated, kind, title, spec, owner, status, path,"
            " size_bytes, width, height, duration_s, limit_id, parent_id, script_id, meta, notes,"
            " must_have) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                campaign_id,
                int(lane_id or 0),
                now,
                now,
                kind,
                title,
                _spec_text(spec),
                owner,
                status,
                str(path or ""),
                int(size_bytes or 0),
                int(width or 0),
                int(height or 0),
                float(duration_s or 0),
                limit_id or "",
                int(parent_id or 0),
                int(script_id or 0),
                json.dumps(meta or {}),
                notes,
                json.dumps(lines),
            ),
        )
        aid = cur.lastrowid
    return get_asset(aid)  # type: ignore[return-value]


ASSET_UPDATABLE = (
    "title",
    "lane_id",
    "spec",
    "owner",
    "status",
    "path",
    "size_bytes",
    "width",
    "height",
    "duration_s",
    "limit_id",
    "script_id",
    "meta",
    "notes",
    "superseded_by",
    "must_have",
)


def is_retired(asset: dict[str, Any]) -> bool:
    """Out of play (superseded, or a pruned tombstone): hidden from the review queue and counts."""
    return asset.get("status") in RETIRED_STATUSES or is_pruned(asset)


def is_pruned(asset: dict[str, Any]) -> bool:
    """A tombstone the retention prune left: the row stays (a chain still names it), the file went.
    A row given a file again is NOT a tombstone, whatever its meta still says."""
    meta = asset.get("meta") or {}
    return isinstance(meta, dict) and bool(meta.get("pruned")) and not asset.get("path")


def _ints(value: Any) -> list[int]:
    out = []
    for v in value if isinstance(value, list) else [value]:
        if isinstance(v, bool):
            continue
        if isinstance(v, int):
            out.append(v)
        elif isinstance(v, str) and v.isascii() and v.isdigit():  # '²'.isdigit() is True; int('²') isn't
            out.append(int(v))
    return out


def scan_ids(obj: Any, keys: tuple[str, ...] = ("asset_id", "clip")) -> set[int]:
    """Asset ids anywhere under ``obj`` held by one of ``keys`` (a montage's sequence/timeline)."""
    found: set[int] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys:
                found.update(_ints(v))
            else:
                found |= scan_ids(v, keys)
    elif isinstance(obj, list):
        for v in obj:
            found |= scan_ids(v, keys)
    return found


def depends_on(asset: dict[str, Any]) -> set[int]:
    """The assets ``asset`` was made FROM — what must outlive it: its ``parent_id`` chain link, a
    montage's ``meta.inputs``, and the clip ids in its sequence/timeline."""
    meta = asset.get("meta") if isinstance(asset.get("meta"), dict) else {}
    deps = set(_ints(asset.get("parent_id") or 0)) - {0}
    deps.update(_ints(meta.get("inputs") or []))
    for key in ("sequence", "timeline"):
        deps |= scan_ids(meta.get(key))
    deps.discard(int(asset.get("id") or 0))
    return deps


def _superseded_by_ids(value: Any) -> list[int]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        value = [v for v in value.replace(",", " ").split() if v]
    if isinstance(value, (int, float)):
        value = [value]
    try:
        return sorted({int(str(v).lstrip("#")) for v in value})
    except (TypeError, ValueError):
        raise ValueError(f"superseded_by must be a list of asset ids — got {value!r}") from None


def _check_replacements(conn: sqlite3.Connection, row: dict[str, Any], ids: list[int]) -> None:
    for rid in ids:
        if rid == row["id"]:
            raise ValueError(f"asset #{rid} can't supersede itself")
        r = conn.execute("SELECT campaign_id, status FROM assets WHERE id = ?", (rid,)).fetchone()
        if r is None or r["campaign_id"] != row["campaign_id"]:
            raise ValueError(f"superseded_by: no asset #{rid} in campaign {row['campaign_id']}")
        if r["status"] in RETIRED_STATUSES:
            raise ValueError(f"superseded_by: asset #{rid} is itself superseded — name the take that replaces it")


# What the agent may still touch on an asset the operator APPROVED: its notes. Everything
# else — status, file, dims, limit, spec — is what was approved, and stays that way.
APPROVED_MUTABLE = ("notes",)


def failed_take(asset: dict[str, Any]) -> dict[str, Any] | None:
    """The ``meta.failed`` record of a take kept from a failed shoot (None for a clean one)."""
    meta = asset.get("meta") or {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta or "{}")
        except json.JSONDecodeError:
            return None
    failed = meta.get("failed") if isinstance(meta, dict) else None
    return failed or None


def _open_notes(conn: sqlite3.Connection, asset_ids: list[int], state: str = "open") -> str:
    """The open (or ``state``) notes on these assets, and the reopened ones they answered, as "note 3, note 5"
    ("" = none). See notes.py."""
    marks = ", ".join("?" * len(asset_ids))
    rows = conn.execute(
        f"SELECT id FROM notes WHERE state = ? AND (asset_id IN ({marks}) OR answer_asset_id IN ({marks})) ORDER BY id",
        [state, *asset_ids, *asset_ids],
    )
    return ", ".join(f"note {r['id']}" for r in rows)


def _origin(conn: sqlite3.Connection, row: dict[str, Any]) -> tuple[str, int]:
    """What an asset goes back to: the shot script it was recorded from, else the first asset in its
    chain. A re-shoot of a script and a re-cut of a take share it with the one they replace."""
    seen: set[int] = set()
    while not row.get("script_id") and row["id"] not in seen and int(row.get("parent_id") or 0):
        seen.add(row["id"])
        up = conn.execute("SELECT * FROM assets WHERE id = ?", (int(row["parent_id"]),)).fetchone()
        if up is None:
            break
        row = _row(up)
    return ("script", int(row["script_id"])) if row.get("script_id") else ("asset", int(row["id"]))


def _replaces(conn: sqlite3.Connection, row: dict[str, Any]) -> list[int]:
    """The assets this one takes the place of: those superseded by it, and, since an asset with open
    notes can't be superseded yet, earlier ones of its kind with open notes and the same origin."""
    named = [
        r["id"]
        for r in map(_row, conn.execute("SELECT * FROM assets WHERE superseded_by != '[]'").fetchall())
        if int(row["id"]) in _ints(r["superseded_by"])
    ]
    noted = conn.execute(
        "SELECT * FROM assets WHERE id < ? AND kind = ? AND id IN (SELECT asset_id FROM notes WHERE state = 'open'"
        " UNION SELECT answer_asset_id FROM notes WHERE state = 'open')",
        (row["id"], row["kind"]),
    ).fetchall()
    mine = _origin(conn, row) if noted else None
    return named + [r["id"] for r in map(_row, noted) if _origin(conn, r) == mine]


def update_asset(asset_id: int, *, allow_failed_take: bool = False, **fields: Any) -> dict[str, Any]:
    """Agent-side update. Refuses approve/reject and enforces the ready-for-review gate.
    A new file under an asset already up for review has to pass that gate too, or it goes back.

    An APPROVED asset is frozen for the agent (only ``notes`` may change): it can't be moved
    back to an earlier status, re-pointed at another file, or have its limit swapped. Every
    check runs against the row as it is INSIDE the write lock, so an operator approval that
    lands between the agent's read and its write can't be overwritten.
    """
    changes = {k: v for k, v in fields.items() if k in ASSET_UPDATABLE and v is not None}
    if "status" in changes:
        wanted = str(changes["status"]).strip().lower()
        if wanted in ("approved", "rejected"):
            raise ValueError("only the operator approves or rejects — mark it ready_for_review and ask them")
        changes["status"] = _choice(wanted, AGENT_ASSET_STATUSES, "status")
    if "owner" in changes:
        changes["owner"] = _choice(changes["owner"], OWNERS, "owner")
    if changes.get("limit_id") and limits.get(changes["limit_id"]) is None:
        raise ValueError(f"unknown limit {changes['limit_id']!r} — campaign_limits lists them")
    if "spec" in changes:
        changes["spec"] = _spec_text(changes["spec"])
    if "meta" in changes:
        changes["meta"] = json.dumps(changes["meta"] or {})
    if "must_have" in changes:
        changes["must_have"] = json.dumps(musts.clean(changes["must_have"]))
    replacements = _superseded_by_ids(changes.pop("superseded_by", None))
    if replacements and changes.get("status") != "superseded":
        raise ValueError("superseded_by only goes with status='superseded'")
    with _write() as conn:
        cur = conn.execute("SELECT * FROM assets WHERE id = ?", (int(asset_id),)).fetchone()
        if cur is None:
            raise ValueError(f"no asset with id {asset_id}")
        row = _row(cur)
        if row["status"] == "approved":
            if changes.get("status") == "superseded":
                raise ValueError(
                    f"asset #{asset_id} is approved — only the operator can supersede an approved asset "
                    "(the gallery's Supersede button). Ask them; the replacement can go to review meanwhile"
                )
            frozen = sorted(k for k in changes if k not in APPROVED_MUTABLE)
            if frozen:
                raise ValueError(
                    f"asset #{asset_id} is approved — the agent can't change its {', '.join(frozen)}. "
                    "Register the new take as a new asset instead of changing what was approved"
                )
        if changes.get("path") and is_pruned({**row, "path": ""}) and "meta" not in changes:
            # a tombstone given a file again is back in play: drop the prune record
            changes["meta"] = json.dumps({k: v for k, v in (row.get("meta") or {}).items() if k != "pruned"})
        if changes.get("status") == "superseded":
            _check_replacements(conn, row, replacements)
            if open_ids := _open_notes(conn, [row["id"]]):
                raise ValueError(
                    f"asset #{asset_id} has notes from the operator that aren't answered ({open_ids}): answer each "
                    "with campaign_note_answer, then retire it"
                )
            if _open_notes(conn, [row["id"]], "draft"):
                raise ValueError(
                    f"the operator is reviewing asset #{asset_id} and hasn't finished: leave it in place until they "
                    "approve it or send it back. The replacement can go to review meanwhile"
                )
            changes["superseded_by"] = json.dumps(replacements)
        elif "status" in changes and row["status"] == "superseded":
            changes["superseded_by"] = "[]"  # brought back into play
        merged = {**row, **changes}
        # a new file under an asset that is already up for review has to pass the same checks
        swapped = row["status"] == "ready_for_review" and "status" not in changes
        swapped = swapped and changes.get("path", row["path"]) != row["path"]
        if changes.get("status") == "ready_for_review" or swapped:
            problems = review_gate(merged) + pacing_hold(merged) + _must_have_hold(conn, merged)
            if failed_take(merged) and not allow_failed_take:
                problems.append(
                    f"it is a FAILED take ({row.get('notes') or 'failed mid-shoot'}) — the footage stops at "
                    "the failure, usually with the failing step in frame. Render the good part "
                    "(campaign_render) and offer that, or pass allow_failed_take=true if the take "
                    "itself really is the deliverable"
                )
            if open_ids := _open_notes(conn, [int(asset_id), *_replaces(conn, merged)]):
                problems.append(f"the operator's notes aren't all answered ({open_ids}): campaign_notes lists them")
            if problems and swapped:
                changes["status"] = "rendered" if merged["path"] else "planned"
            elif problems:
                raise ValueError("not ready for review: " + "; ".join(problems))
        if changes:
            sets = ", ".join(f"{k} = ?" for k in changes)
            conn.execute(
                f"UPDATE assets SET {sets}, updated = ? WHERE id = ?", (*changes.values(), _now(), int(asset_id))
            )
    return get_asset(asset_id)  # type: ignore[return-value]


def delete_assets(asset_ids: list[int]) -> int:
    """Remove asset rows (never an approved one). Returns how many went."""
    ids = [int(i) for i in asset_ids]
    if not ids:
        return 0
    with _write() as conn:
        cur = conn.execute(
            f"DELETE FROM assets WHERE status != 'approved' AND id IN ({', '.join('?' * len(ids))})", ids
        )
        return cur.rowcount


# Never pruned, whatever a plan says: the operator's approval, and what waits on their review.
PRUNE_PROTECTED = ("approved", "ready_for_review")


def _path_refs(conn: sqlite3.Connection, path: str, exclude_id: int) -> list[sqlite3.Row]:
    """Rows OTHER than ``exclude_id`` that name ``path`` — as their file, or anywhere in their meta
    (a bookended clip's raw master, a take's stills, its timing log). A tombstone's meta doesn't
    count: it names files that are already gone."""
    needle = json.dumps(path)[1:-1]  # the path as it appears inside the meta JSON
    return conn.execute(
        "SELECT id, status, path = ? AS path_hit FROM assets WHERE id != ? AND (path = ? OR (instr(meta, ?) > 0"
        " AND (path != '' OR (CASE WHEN json_valid(meta) THEN json_extract(meta, '$.pruned') END) IS NULL)))",
        (path, int(exclude_id), path, needle),
    ).fetchall()


def prune_asset(asset_id: int, *, expect_status: str, expect_path: str, mode: str, record: dict[str, Any],
                pending: frozenset[int] | set[int] = frozenset()) -> tuple[str, str]:  # fmt: skip
    """The retention prune's ONE write: tombstone a row (keep it, clear its file) or delete it.

    Every check runs on the live table INSIDE the write lock, so a plan made a moment ago can't
    act on anything that changed since:

    * the row's status and file must still be what the plan saw; approved or ready-for-review
      is refused outright;
    * nothing live may depend on it — a row (not a tombstone) whose parent chain, montage inputs
      or sequence names it, or a lane that made it its hero. An approval of a CHILD landing
      mid-run therefore protects the parent too (execute() goes children-first, so the child is
      decided before its parent is touched);
    * its file may not be another row's file, nor named in a live row's meta (a raw master, a
      take's stills) — except by a row still ``pending`` in this same run (a take whose stills go
      first; two rows sharing one file — the file is then left for the LAST of them to unlink);
    * ``delete`` becomes ``tombstone`` while any other row still names it (parent_id,
      superseded_by, inputs), so no chain is left dangling — whichever campaign it is in.

    Returns ``(path the caller may now unlink — '' for none, the mode actually used)``.
    Raises ValueError when the row may not be pruned."""
    if mode not in ("tombstone", "delete"):
        raise ValueError(f"mode must be tombstone or delete — got {mode!r}")
    aid = int(asset_id)
    with _write() as conn:
        cur = conn.execute("SELECT * FROM assets WHERE id = ?", (aid,)).fetchone()
        if cur is None:
            raise ValueError(f"asset #{asset_id} is gone")
        row = _row(cur)
        if row["status"] in PRUNE_PROTECTED:
            raise ValueError(f"asset #{asset_id} is {row['status']} — never pruned")
        if row["status"] != expect_status or str(row.get("path") or "") != str(expect_path or ""):
            raise ValueError(f"asset #{asset_id} changed since the plan was made — left alone")
        hero = conn.execute("SELECT id FROM lanes WHERE hero_asset_id = ?", (aid,)).fetchone()
        if hero is not None:
            raise ValueError(f"asset #{asset_id} is lane {hero['id']}'s hero — left alone")
        # Who names this id at all (a cheap superset; depends_on decides).
        named = [
            _row(r)
            for r in conn.execute(
                "SELECT * FROM assets WHERE id != ? AND (parent_id = ? OR instr(meta, ?) > 0 OR instr(superseded_by, ?) > 0)",
                (aid, aid, str(aid), str(aid)),
            )
        ]
        for o in named:
            if aid in depends_on(o) and not is_pruned(o):
                raise ValueError(f"#{o['id']} ({o['status']}) depends on asset #{asset_id} — left alone")
        path = str(row.get("path") or "")
        unlink = path
        if path:
            refs = _path_refs(conn, path, aid)
            others = [r for r in refs if r["id"] not in pending]
            if others:
                raise ValueError(f"asset #{asset_id}'s file is still named by #{others[0]['id']} — left alone")
            if any(r["path_hit"] for r in refs):
                # the same FILE is another pending row's too: prune this row, leave the file for the
                # last row that names it — a file is deleted only once nothing names it
                unlink = ""
        if mode == "delete" and any(aid in depends_on(o) or aid in _ints(o.get("superseded_by") or []) for o in named):
            mode = "tombstone"
        if mode == "delete":
            conn.execute("DELETE FROM assets WHERE id = ? AND status NOT IN ('approved', 'ready_for_review')", (aid,))
        else:
            meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
            meta = {**meta, "pruned": record}
            conn.execute(
                "UPDATE assets SET path = '', meta = ?, updated = ? WHERE id = ?"
                " AND status NOT IN ('approved', 'ready_for_review')",
                (json.dumps(meta), _now(), aid),
            )
    return unlink, mode


# ── the archive queue (archive.py) ───────────────────────────────────────────
def enqueue_archive(asset_id: int, campaign_id: int = 0, stage: str = "upload") -> None:
    """Queue an APPROVED asset for the protoContent archive. Re-queuing resets its retry clock
    (an operator's re-approve or a backfill is a fresh attempt); the stage only moves forward."""
    with _write() as conn:
        conn.execute(
            "INSERT INTO archive_queue (asset_id, campaign_id, queued_at, stage, attempts, next_at, last_error)"
            " VALUES (?, ?, ?, ?, 0, '', '') ON CONFLICT(asset_id) DO UPDATE SET campaign_id = excluded.campaign_id,"
            " attempts = 0, next_at = '', last_error = ''",
            (int(asset_id), int(campaign_id or 0), _now(), stage),
        )


def enqueue_archive_new(asset_id: int, campaign_id: int = 0) -> bool:
    """Queue an asset only if it isn't queued already — never resets a parked row's retry clock
    (that's what an explicit backfill is for). True when it was added."""
    with _write() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO archive_queue (asset_id, campaign_id, queued_at) VALUES (?, ?, ?)",
            (int(asset_id), int(campaign_id or 0), _now()),
        )
        return cur.rowcount > 0


def archive_queue() -> list[dict[str, Any]]:
    return _read("SELECT * FROM archive_queue ORDER BY asset_id")


def update_archive_queue(asset_id: int, **fields: Any) -> None:
    keys = [k for k in fields if k in ("stage", "attempts", "next_at", "last_error", "campaign_id")]
    if not keys:
        return
    with _write() as conn:
        conn.execute(
            f"UPDATE archive_queue SET {', '.join(f'{k} = ?' for k in keys)} WHERE asset_id = ?",
            (*[fields[k] for k in keys], int(asset_id)),
        )


def dequeue_archive(asset_ids: list[int]) -> None:
    ids = [int(i) for i in asset_ids]
    if ids:
        with _write() as conn:
            conn.execute(f"DELETE FROM archive_queue WHERE asset_id IN ({', '.join('?' * len(ids))})", ids)


def set_archive_meta(asset_id: int, record: dict[str, Any]) -> dict[str, Any]:
    """Record ``meta.archive`` on an asset — the ONE meta key the archive writes, approved rows
    included (the agent's update_asset can't touch an approved row; this isn't an agent path).
    Everything else on the row stays exactly as approved."""
    with _write() as conn:
        cur = conn.execute("SELECT meta FROM assets WHERE id = ?", (int(asset_id),)).fetchone()
        if cur is None:
            raise ValueError(f"no asset with id {asset_id}")
        try:
            meta = json.loads(cur["meta"] or "{}")
        except json.JSONDecodeError:
            meta = {}
        meta = meta if isinstance(meta, dict) else {}
        meta["archive"] = record
        conn.execute("UPDATE assets SET meta = ? WHERE id = ?", (json.dumps(meta), int(asset_id)))
    return get_asset(asset_id)  # type: ignore[return-value]


def set_archive_slug(campaign_id: int, slug: str) -> None:
    with _write() as conn:
        conn.execute("UPDATE campaigns SET archive_slug = ? WHERE id = ?", (slug, int(campaign_id)))


# ── collections: moving and copying assets between campaigns (library.py) ────
def move_rows(moves: dict[int, int], campaign_id: int, *, allow_approved: bool = False) -> int:
    """Re-home asset rows ``{asset_id: lane_id}`` in ``campaign_id`` — one transaction. The rows
    keep their ids (so every chain that names them still reads), their files and their status.
    An APPROVED row moves only when ``allow_approved`` (the operator's route): checked under the
    lock, so an approval landing mid-plan can't be moved by the agent."""
    if not moves:
        return 0
    require_campaign(campaign_id)
    now = _now()
    with _write() as conn:
        for aid in moves:
            r = conn.execute("SELECT status FROM assets WHERE id = ?", (int(aid),)).fetchone()
            if r is None:
                raise ValueError(f"no asset with id {aid}")
            if r["status"] == "approved" and not allow_approved:
                raise ValueError(f"asset #{aid} is approved — only the operator moves an approved asset")
        for aid, lane in moves.items():
            conn.execute(
                "UPDATE assets SET campaign_id = ?, lane_id = ?, updated = ? WHERE id = ?",
                (int(campaign_id), int(lane or 0), now, int(aid)),
            )
            conn.execute("UPDATE notes SET campaign_id = ? WHERE asset_id = ?", (int(campaign_id), int(aid)))
    return len(moves)


_CLONE_COLS = (
    "kind", "title", "spec", "owner", "status", "path", "size_bytes", "width", "height", "duration_s",
    "limit_id", "parent_id", "script_id", "meta", "notes", "review_note", "reviewed_at", "superseded_by",
    "must_have",
)  # fmt: skip


def clone_asset(row: dict[str, Any], campaign_id: int, lane_id: int, *, allow_approved: bool = False) -> dict[str, Any]:
    """Insert a COPY of ``row`` (an asset dict, already re-pointed by the caller) into
    ``campaign_id``. Only the operator's route may land an ``approved`` copy; the agent's copy of
    an approved asset is refused here — the caller demotes it to ready_for_review first."""
    require_campaign(campaign_id)
    status = _choice(row.get("status") or "planned", ASSET_STATUSES, "status")
    if status in ("approved", "rejected") and not allow_approved:
        raise ValueError(f"only the operator lands an {status} copy — copy it as ready_for_review")
    vals = {k: row.get(k) for k in _CLONE_COLS}
    vals["status"] = status
    vals["spec"] = _spec_text(vals.get("spec"))
    vals["meta"] = json.dumps(vals.get("meta") or {})
    vals["superseded_by"] = json.dumps(list(vals.get("superseded_by") or []))
    vals["must_have"] = json.dumps(list(vals.get("must_have") or []))
    for k in ("title", "path", "limit_id", "notes", "review_note", "reviewed_at"):
        vals[k] = str(vals.get(k) or "")
    for k in ("size_bytes", "width", "height", "parent_id", "script_id"):
        vals[k] = int(vals.get(k) or 0)
    vals["duration_s"] = float(vals.get("duration_s") or 0)
    vals["owner"] = _choice(vals.get("owner") or "agent", OWNERS, "owner")
    now = _now()
    cols = ["campaign_id", "lane_id", "created", "updated", *vals]
    with _write() as conn:
        cur = conn.execute(
            f"INSERT INTO assets ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            (int(campaign_id), int(lane_id or 0), now, now, *vals.values()),
        )
        aid = cur.lastrowid
    return get_asset(aid)  # type: ignore[return-value]


def set_meta_paths(asset_id: int, *, path: str | None = None, meta: dict[str, Any] | None = None, **ints: Any) -> None:
    """Library-internal: re-point a freshly copied row (its file, meta paths, remapped ids)."""
    sets, args = [], []
    if path is not None:
        sets.append("path = ?")
        args.append(path)
    if meta is not None:
        sets.append("meta = ?")
        args.append(json.dumps(meta))
    for k in ("parent_id",):
        if k in ints:
            sets.append(f"{k} = ?")
            args.append(int(ints[k] or 0))
    if "superseded_by" in ints:
        sets.append("superseded_by = ?")
        args.append(json.dumps(list(ints["superseded_by"] or [])))
    if not sets:
        return
    with _write() as conn:
        conn.execute(f"UPDATE assets SET {', '.join(sets)} WHERE id = ?", (*args, int(asset_id)))


def pacing_hold(asset: dict[str, Any]) -> list[str]:
    """Why pacing holds an asset back from the AGENT's ready_for_review ([] = it doesn't). Only the
    agent's move is held: the operator's approve/reject and collection copies don't check it (#67)."""
    meta = asset.get("meta") or {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta or "{}")
        except ValueError:
            meta = {}
    held = (meta.get("pacing") or {}).get("held") or []
    if not held or (meta.get("pacing_kept") or {}).get("reason"):
        return []
    return [
        "pacing HELD it — " + "; ".join(held) + ". Fix the cut (campaign_render again), or keep it on "
        "purpose with keep_pacing='<why it's right as it is>'"
    ]


# What always takes the must-haves of the asset it was made from. A still or a GIF takes them only from
# an asset planned as a still or a GIF: beside a clip, it's one frame of it or a smaller companion, not
# the file the list is about.
INHERITS_MUST_HAVE = ("clip", "montage")


def _must_have_of(conn: sqlite3.Connection, asset: dict[str, Any]) -> tuple[list[str], int]:
    row, seen = asset, set()
    while True:
        lines = row.get("must_have") or []
        lines = json.loads(lines) if isinstance(lines, str) else lines
        kind = asset.get("kind")
        if lines and (row["id"] == asset["id"] or kind in INHERITS_MUST_HAVE or kind == row.get("kind")):
            return lines, int(row["id"])
        seen.add(row["id"])
        parent = int(row.get("parent_id") or 0)
        if not parent or parent in seen:
            return [], 0
        cur = conn.execute("SELECT * FROM assets WHERE id = ?", (parent,)).fetchone()
        if cur is None:
            return [], 0
        row = _row(cur)


def must_have_of(asset: dict[str, Any]) -> tuple[list[str], int]:
    """An asset's must-haves and the id of the asset they're written on: its own, else those of the
    nearest asset it was made from (a render has its take's). ``([], 0)`` when there are none."""
    conn = connect()
    try:
        return _must_have_of(conn, asset)
    finally:
        conn.close()


def _must_have_hold(conn: sqlite3.Connection, merged: dict[str, Any]) -> list[str]:
    """Why its must-haves keep an asset from the AGENT's ready_for_review (#79)."""
    if merged.get("kind") == "copy_ref":
        return []
    lines, _ = _must_have_of(conn, merged)
    meta = merged.get("meta")
    return musts.problems(lines, {**merged, "meta": json.loads(meta or "{}") if isinstance(meta, str) else meta})


def review_gate(asset: dict[str, Any]) -> list[str]:
    """Why an asset can't be offered for review ([] = it can)."""
    if asset.get("kind") == "copy_ref":
        return []
    problems: list[str] = []
    p = str(asset.get("path") or "")
    if not p:
        return ["it has no file yet — render or capture it first"]
    f = Path(p)
    if not f.is_file():
        return [f"its file is missing ({p})"]
    try:
        size = f.stat().st_size
    except OSError:  # gone between is_file() and stat()
        return [f"its file is missing ({p})"]
    if asset.get("limit_id"):
        problems += limits.check(
            asset["limit_id"],
            size=size,
            width=asset.get("width") or None,
            height=asset.get("height") or None,
            fmt=f.suffix.lstrip("."),
            duration=asset.get("duration_s") or None,
        )
    return problems


def review(asset_id: int, decision: str, note: str = "", superseded_by: Any = None) -> dict[str, Any]:
    """OPERATOR-only: approve, reject or supersede. Called from the gated gallery route, never a tool.

    ``supersede`` is the only way an APPROVED asset leaves play (the agent is refused)."""
    decision = (decision or "").strip().lower()
    status = {
        "approve": "approved",
        "approved": "approved",
        "reject": "rejected",
        "rejected": "rejected",
        "supersede": "superseded",
        "superseded": "superseded",
    }.get(decision)
    if status is None:
        raise ValueError("decision must be approve, reject or supersede")
    replacements = _superseded_by_ids(superseded_by)
    if replacements and status != "superseded":
        raise ValueError("superseded_by only goes with decision 'supersede'")
    with _write() as conn:
        # Gate the row as it is under the lock — not a copy read before an agent write landed.
        cur = conn.execute("SELECT * FROM assets WHERE id = ?", (int(asset_id),)).fetchone()
        if cur is None:
            raise ValueError(f"no asset with id {asset_id}")
        row = _row(cur)
        if status == "approved":
            problems = review_gate(row)
            if problems:
                raise ValueError("can't approve: " + "; ".join(problems))
        if status == "superseded":
            _check_replacements(conn, row, replacements)
            sup = json.dumps(replacements)
        else:
            sup = "[]"
        now = _now()
        conn.execute(
            "UPDATE assets SET status = ?, review_note = ?, reviewed_at = ?, superseded_by = ?, updated = ?"
            " WHERE id = ?",
            (status, note or "", now, sup, now, int(asset_id)),
        )
    return get_asset(asset_id)  # type: ignore[return-value]


def get_asset(asset_id: int) -> dict[str, Any] | None:
    rows = _read("SELECT * FROM assets WHERE id = ?", (int(asset_id),))
    return rows[0] if rows else None


def children(parent_id: int, kind: str = "") -> list[dict[str, Any]]:
    """Rows whose ``parent_id`` is ``parent_id`` — in EVERY campaign (a move can split a family)."""
    sql, args = "SELECT * FROM assets WHERE parent_id = ?", [int(parent_id)]
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    return _read(sql + " ORDER BY id", tuple(args))


def any_file_under(folder: str) -> bool:
    """True when any row, in any campaign, has its file somewhere under ``folder``."""
    # the platform's separator (a Windows desktop stores C:\\…\\); LIKE is case-blind for ASCII,
    # which can only over-match — i.e. keep a folder — never under-match
    prefix = str(Path(folder)).rstrip("/\\") + os.sep
    esc = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    conn = connect()
    try:
        return (
            conn.execute("SELECT 1 FROM assets WHERE path LIKE ? ESCAPE '\\' LIMIT 1", (esc + "%",)).fetchone()
            is not None
        )
    finally:
        conn.close()


def list_assets(campaign_id: int = 0, *, status: str = "", lane_id: int = 0, kind: str = "") -> list[dict[str, Any]]:
    sql, args = "SELECT * FROM assets WHERE 1=1", []
    if campaign_id:
        sql += " AND campaign_id = ?"
        args.append(int(campaign_id))
    if status:
        sql += " AND status = ?"
        args.append(status)
    if lane_id:
        sql += " AND lane_id = ?"
        args.append(int(lane_id))
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    return _read(sql + " ORDER BY id", tuple(args))


_STAMP = re.compile(r"(?<!\d)(\d{8}-\d{6})(?!\d)")


def _stamp_iso(stamp: str) -> str:
    """A ``YYYYMMDD-HHMMSS`` folder stamp (always written in UTC) → ISO-8601 UTC, or ''."""
    try:
        return datetime.strptime(stamp, "%Y%m%d-%H%M%S").replace(tzinfo=UTC).isoformat(timespec="seconds")
    except ValueError:
        return ""


def asset_times(asset: dict[str, Any]) -> dict[str, str]:
    """When an asset's row and its FILE came to be — ISO-8601 UTC strings ('' when unknown).

    * ``created_at`` / ``updated_at`` — the row (a planned asset's row can predate its file
      by hours).
    * ``made_at`` — when the file itself was produced: the newest ``YYYYMMDD-HHMMSS`` stamp in
      its path (shots/<name>-<stamp>/…, renders/<take>/<stamp>/…), else the file's mtime.
      ``made_from`` says which ("stamp" | "mtime" | "").
    * ``take_at`` — for a render, the source take's stamp (the older stamp in the path, from
      the take folder) when it differs from ``made_at``.
    """
    out = {
        "created_at": str(asset.get("created") or ""),
        "updated_at": str(asset.get("updated") or ""),
        "made_at": "",
        "made_from": "",
        "take_at": "",
    }
    raw = str(asset.get("path") or "")
    if not raw:
        return out
    stamps = [iso for iso in (_stamp_iso(m) for m in _STAMP.findall(str(Path(raw).parent))) if iso]
    if stamps:
        out["made_at"], out["made_from"] = stamps[-1], "stamp"
        earlier = [s for s in stamps[:-1] if s != stamps[-1]]
        if earlier:
            out["take_at"] = earlier[-1]
        return out
    try:
        mtime = Path(raw).expanduser().stat().st_mtime
    except OSError:
        return out
    out["made_at"] = datetime.fromtimestamp(mtime, UTC).isoformat(timespec="seconds")
    out["made_from"] = "mtime"
    return out


# ── milestones ───────────────────────────────────────────────────────────────
def upsert_milestone(
    campaign_id: int,
    title: str = "",
    *,
    milestone_id: int = 0,
    date: str | None = None,
    workstream: str | None = None,
    owner: str | None = None,
    status: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    require_campaign(campaign_id)
    if owner is not None:
        owner = _choice(owner, OWNERS, "owner")
    if status is not None:
        status = _choice(status, MILESTONE_STATUSES, "status")
    now = _now()
    with _write() as conn:
        if milestone_id:
            row = conn.execute(
                "SELECT * FROM milestones WHERE id = ? AND campaign_id = ?", (milestone_id, campaign_id)
            ).fetchone()
            if row is None:
                raise ValueError(f"no milestone {milestone_id} in campaign {campaign_id}")
            conn.execute(
                "UPDATE milestones SET title = ?, date = ?, workstream = ?, owner = ?, status = ?, notes = ?,"
                " updated = ? WHERE id = ?",
                (
                    title or row["title"],
                    row["date"] if date is None else date,
                    row["workstream"] if workstream is None else workstream,
                    row["owner"] if owner is None else owner,
                    row["status"] if status is None else status,
                    row["notes"] if notes is None else notes,
                    now,
                    milestone_id,
                ),
            )
        else:
            if not (title or "").strip():
                raise ValueError("a milestone needs a title")
            cur = conn.execute(
                "INSERT INTO milestones (campaign_id, created, updated, date, title, workstream, owner, status, notes)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    campaign_id,
                    now,
                    now,
                    date or "",
                    title,
                    workstream or "",
                    owner or "agent",
                    status or "todo",
                    notes or "",
                ),
            )
            milestone_id = cur.lastrowid
    return _read("SELECT * FROM milestones WHERE id = ?", (milestone_id,))[0]


def milestones(campaign_id: int) -> list[dict[str, Any]]:
    return _read("SELECT * FROM milestones WHERE campaign_id = ? ORDER BY date, id", (int(campaign_id),))


# ── decisions ────────────────────────────────────────────────────────────────
def upsert_decision(
    campaign_id: int,
    question: str = "",
    *,
    decision_id: int = 0,
    options: list[str] | None = None,
    recommendation: str | None = None,
    answer: str | None = None,
) -> dict[str, Any]:
    require_campaign(campaign_id)
    now = _now()
    with _write() as conn:
        if decision_id:
            row = conn.execute(
                "SELECT * FROM decisions WHERE id = ? AND campaign_id = ?", (decision_id, campaign_id)
            ).fetchone()
            if row is None:
                raise ValueError(f"no decision {decision_id} in campaign {campaign_id}")
            new_answer = row["answer"] if answer is None else answer
            conn.execute(
                "UPDATE decisions SET question = ?, options = ?, recommendation = ?, answer = ?, answered_at = ?,"
                " updated = ? WHERE id = ?",
                (
                    question or row["question"],
                    row["options"] if options is None else json.dumps(list(options)),
                    row["recommendation"] if recommendation is None else recommendation,
                    new_answer,
                    (now if answer else row["answered_at"]) if new_answer else "",
                    now,
                    decision_id,
                ),
            )
        else:
            if not (question or "").strip():
                raise ValueError("a decision needs a question")
            cur = conn.execute(
                "INSERT INTO decisions (campaign_id, created, updated, question, options, recommendation, answer,"
                " answered_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    campaign_id,
                    now,
                    now,
                    question,
                    json.dumps(list(options or [])),
                    recommendation or "",
                    answer or "",
                    now if answer else "",
                ),
            )
            decision_id = cur.lastrowid
    return _read("SELECT * FROM decisions WHERE id = ?", (decision_id,))[0]


def decisions(campaign_id: int) -> list[dict[str, Any]]:
    return _read("SELECT * FROM decisions WHERE campaign_id = ? ORDER BY id", (int(campaign_id),))


# ── shot scripts ─────────────────────────────────────────────────────────────
def save_script(campaign_id: int, name: str, body: dict[str, Any]) -> dict[str, Any]:
    require_campaign(campaign_id)
    if not (name or "").strip():
        raise ValueError("a shot script needs a name")
    now = _now()
    with _write() as conn:
        conn.execute(
            "INSERT INTO scripts (campaign_id, created, updated, name, body) VALUES (?,?,?,?,?)"
            " ON CONFLICT(campaign_id, name) DO UPDATE SET body = excluded.body, updated = excluded.updated",
            (campaign_id, now, now, name.strip(), json.dumps(body)),
        )
    return _read("SELECT * FROM scripts WHERE campaign_id = ? AND name = ?", (campaign_id, name.strip()))[0]


def get_script(script_id: int) -> dict[str, Any] | None:
    rows = _read("SELECT * FROM scripts WHERE id = ?", (int(script_id),))
    return rows[0] if rows else None


def scripts(campaign_id: int) -> list[dict[str, Any]]:
    return _read("SELECT * FROM scripts WHERE campaign_id = ? ORDER BY id", (int(campaign_id),))


# ── the progress summary ─────────────────────────────────────────────────────
def status_summary(campaign_id: int, today: str = "") -> dict[str, Any]:
    """Who is each open item waiting on — the operator or the agent — plus counts."""
    camp = require_campaign(campaign_id)
    today = today or datetime.now(UTC).date().isoformat()
    assets = list_assets(campaign_id)
    lane_names = {ln["id"]: ln["name"] for ln in lanes(campaign_id)}
    counts = {s: 0 for s in ASSET_STATUSES if s not in RETIRED_STATUSES}
    superseded = pruned = 0
    for a in assets:
        if is_retired(a):  # superseded, or a pruned tombstone — counted apart, never as the other
            if a["status"] in RETIRED_STATUSES:
                superseded += 1
            else:
                pruned += 1
        else:
            counts[a["status"]] = counts.get(a["status"], 0) + 1

    on_operator: list[dict[str, str]] = []
    on_agent: list[dict[str, str]] = []

    def _label(a: dict[str, Any]) -> str:
        lane = lane_names.get(a["lane_id"], "")
        return f"#{a['id']} {a['kind']} — {a['title'] or '(untitled)'}" + (f" [{lane}]" if lane else "")

    for d in decisions(campaign_id):
        if not d["answer"]:
            rec = f" (recommend: {d['recommendation']})" if d["recommendation"] else ""
            on_operator.append({"item": f"decision #{d['id']}: {d['question']}{rec}", "why": "needs an answer"})
    from . import notes

    open_notes = {aid: c["open"] for aid, c in notes.counts(campaign_id).items()}
    for a in assets:
        if is_retired(a):
            continue
        if (n := open_notes.get(a["id"])) and a["status"] != "ready_for_review":
            on_agent.append({"item": _label(a), "why": f"{n} note{'s' * (n > 1)} to answer (campaign_notes)"})
        if a["status"] == "ready_for_review":
            on_operator.append({"item": _label(a), "why": "awaiting approval in the gallery"})
        elif a["status"] == "rejected":
            note = f": {a['review_note']}" if a["review_note"] else ""
            if not open_notes.get(a["id"]):  # its notes, listed above, say what to rework
                on_agent.append({"item": _label(a), "why": f"rejected — rework{note}"})
        elif a["status"] != "approved":
            who = on_operator if a["owner"] == "operator" else on_agent
            who.append({"item": _label(a), "why": f"{a['status']} — {a['owner']} records/produces it"})
    for m in milestones(campaign_id):
        if m["status"] in ("done", "dropped"):
            continue
        overdue = bool(m["date"]) and m["date"] < today
        why = f"{m['status']}, due {m['date'] or 'undated'}" + (" — OVERDUE" if overdue else "")
        (on_operator if m["owner"] == "operator" else on_agent).append(
            {"item": f"milestone: {m['title']}" + (f" ({m['workstream']})" if m["workstream"] else ""), "why": why}
        )

    total = sum(1 for a in assets if not is_retired(a))  # superseded takes don't count
    done = counts.get("approved", 0)
    return {
        "campaign": {k: camp[k] for k in ("id", "name", "status", "goal", "target_metric", "launch_window")},
        "counts": counts,
        "progress": {"approved": done, "total": total},
        "superseded": superseded,
        "pruned": pruned,
        "on_operator": on_operator,
        "on_agent": on_agent,
    }

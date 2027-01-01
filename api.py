"""HTTP surface — two routers, two prefixes (plugin-view rule 1).

* ``/plugins/campaign/view`` — the gallery page, PUBLIC (an iframe navigation carries no bearer).
* ``/plugins/campaign/open/{id}`` — "Open in new tab": PUBLIC, but it serves a file ONLY for a
  short-lived signed link (``openlink.py``) that the gated mint route below hands the operator.
* ``/api/plugins/campaign/*`` — data, media, the review action and the open-link mint, behind
  the host's default-deny operator auth. The page reaches them through the DS kit's authed fetch
  and turns media into blob: URLs, so no media URL is public without a fresh signature.

The file route serves an asset only when its resolved path (symlinks followed) sits inside
the plugin's media root — a row pointing anywhere else is refused, whatever wrote it.

Approve/reject lives ONLY here: there is no agent tool for it. It's the operator's call. So
does superseding an APPROVED asset (decision ``supersede``) — the agent may supersede only
what isn't approved.
"""

# NOTE: no `from __future__ import annotations` here — the route signatures annotate with
# classes imported inside the builder (the host-free rule), and FastAPI resolves string
# annotations against MODULE globals, where those names don't exist.
import logging
from typing import Any, Callable, Literal

log = logging.getLogger("protoagent.plugins.campaign")

MEDIA_TYPES = {
    ".webm": "video/webm",
    ".mp4": "video/mp4",
    ".gif": "image/gif",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
# Anything else in the media dir (an .html or .svg someone dropped in and attached) is served
# as an opaque download — never as a document that could run script on the console's origin.
SAFE_HEADERS = {
    "Cache-Control": "private, max-age=60",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; img-src 'self' data: blob:; media-src 'self' blob:; sandbox",
}
# The public open-link route's file: shown in the tab (inline), never cached or stored by the
# browser, and no Referer (it carries the signature) leaks to anything the document could load.
OPEN_HEADERS = {
    **SAFE_HEADERS,
    "Cache-Control": "private, no-store",
    "Content-Disposition": "inline",
    "Referrer-Policy": "no-referrer",
}


def build_view_router():
    from fastapi import APIRouter
    from fastapi.responses import HTMLResponse

    from .view import PAGE

    router = APIRouter()

    @router.get("/view", response_class=HTMLResponse)
    async def _view() -> HTMLResponse:
        return HTMLResponse(PAGE)

    # "Open in new tab" (openlink.py). On THIS router, not a second one at /plugins/campaign (the
    # host keeps one router per prefix). Public in the manifest (public_paths), so a plain browser
    # tab — or the desktop app's system browser, or the fleet hub's /agents/<slug>/ proxy, which
    # defers to this member's public list — reaches it with no bearer; the signature is the gate.
    @router.get("/open/{asset_id}")
    def _open(asset_id: int, exp: str = "", sig: str = ""):
        import os

        from fastapi import HTTPException
        from fastapi.responses import StreamingResponse

        from . import openlink, store

        a = store.get_asset(asset_id) if 0 < asset_id < 2**63 else None
        p = openlink.resolve(a.get("path") or "") if a and not store.is_pruned(a) else None
        media = MEDIA_TYPES.get(p.suffix.lower()) if p else None
        verdict, fd, st = openlink.open_checked(asset_id, exp, sig, p if media else None)
        if verdict == "expired":
            raise HTTPException(403, "this link has expired — open the image from the gallery again")
        if verdict != "ok":
            raise HTTPException(403, "invalid link")
        # Stream from the descriptor the signature was checked against — never re-open the path.
        f = os.fdopen(fd, "rb")

        def _chunks():  # exactly st_size bytes — the Content-Length — even if the file grows meanwhile
            left = st.st_size
            with f:
                while left > 0 and (chunk := f.read(min(1 << 16, left))):
                    left -= len(chunk)
                    yield chunk

        return StreamingResponse(
            _chunks(), media_type=media, headers={**OPEN_HEADERS, "Content-Length": str(st.st_size)}
        )

    return router


def build_data_router(emit: Callable[[str, dict], Any] | None = None):
    from fastapi import APIRouter, HTTPException
    from fastapi.responses import FileResponse, JSONResponse
    from pydantic import BaseModel, Field

    from . import paths, store

    router = APIRouter()

    class Review(BaseModel):
        decision: Literal["approve", "reject", "supersede"]
        note: str = ""
        superseded_by: list[int] = []

    def _rel_path(raw: str) -> str:
        from pathlib import Path

        if not raw:
            return ""
        try:
            return str(Path(raw).expanduser().resolve().relative_to(paths.media_root().resolve()))
        except (OSError, RuntimeError, ValueError):
            return Path(raw).name

    def _public_asset(a: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "id", "campaign_id", "lane_id", "kind", "title", "owner", "status", "path", "size_bytes", "width",
            "height", "duration_s", "limit_id", "parent_id", "notes", "review_note", "reviewed_at", "updated",
        )  # fmt: skip
        out = {k: a.get(k) for k in keys}
        out["superseded_by"] = list(a.get("superseded_by") or [])
        # created_at / updated_at (the row), made_at (the file: folder stamp or mtime), take_at.
        out.update(store.asset_times(a))
        out["has_file"] = bool(a.get("path")) and paths.is_contained(a["path"])
        # Never the raw filesystem path: relative to the media dir (the gallery's "Copy path"),
        # or just the file name for anything outside it.
        out["path"] = _rel_path(a.get("path") or "")
        out["can_review"] = a.get("status") in ("ready_for_review", "approved", "rejected")
        # Retention: a pruned tombstone (its file went; the row stays so a chain still reads), and
        # a ready-for-review asset nobody has looked at in STALE_REVIEW_DAYS (never auto-deleted).
        from . import retention

        out["pruned"] = store.is_pruned(a)
        age = retention.age_days(_utcnow(), a.get("updated"), a.get("created"))
        out["stale"] = a.get("status") == "ready_for_review" and age is not None and age >= retention.STALE_REVIEW_DAYS
        # Backed up to protoContent (archive.py): the file is on the release and the catalog lists
        # it. Only the display fields — never the repo URL or the release asset id.
        arch = (a.get("meta") or {}).get("archive") if isinstance(a.get("meta"), dict) else None
        out["archived"] = (
            {"at": arch.get("at") or "", "release_tag": arch.get("release_tag") or ""}
            if isinstance(arch, dict) and arch.get("url") and arch.get("cataloged_in")
            else None
        )
        return out

    def _with_notes(campaign_id: int, rows: list[dict[str, Any] | None]) -> list[dict[str, Any]]:
        from . import notes

        n = notes.counts(campaign_id)
        return [{**r, "pinned": n.get(r["id"]) or {"draft": 0, "open": 0, "answered": 0}} for r in rows if r]

    def _safe_public(a: dict[str, Any]) -> dict[str, Any] | None:
        """One malformed row is skipped (and logged), never a 500 for the whole gallery."""
        try:
            return _public_asset(a)
        except Exception as e:  # noqa: BLE001
            log.warning("[campaign] skipping asset #%s in the gallery listing: %s", a.get("id"), e)
            return None

    def _utcnow():
        from datetime import UTC, datetime

        return datetime.now(UTC)

    @router.get("/campaigns")
    def _campaigns(include_archived: bool = False) -> JSONResponse:
        rows = []
        every_campaign = store.list_campaigns(include_archived=True)
        shown = [c for c in every_campaign if include_archived or c.get("status") != "archived"]
        by_campaign: dict[int, list] = {}
        for a in store.list_assets():  # one query, grouped — not one per campaign
            by_campaign.setdefault(a["campaign_id"], []).append(a)
        for c in shown:
            if not isinstance(c, dict) or not c.get("id"):
                continue  # (rows are NOT NULL columns; belt and braces for the listing)
            every = by_campaign.get(c["id"], [])
            every = [a for a in every if isinstance(a, dict) and a.get("status")]  # a malformed row never 500s
            assets = [a for a in every if not store.is_retired(a)]  # superseded takes don't count
            rows.append(
                {
                    "id": c["id"],
                    "name": c.get("name") or "",
                    "status": c.get("status") or "",
                    "launch_window": c.get("launch_window") or "",
                    "assets": len(assets),
                    "review": sum(1 for a in assets if a["status"] == "ready_for_review"),
                    "approved": sum(1 for a in assets if a["status"] == "approved"),
                    "superseded": sum(1 for a in every if a["status"] in store.RETIRED_STATUSES),
                    "pruned": sum(1 for a in every if store.is_pruned(a) and a["status"] not in store.RETIRED_STATUSES),
                    "archived": c.get("status") == "archived",
                }
            )
        hidden = len(every_campaign) - len(shown)
        return JSONResponse({"campaigns": rows, "archived_hidden": hidden})

    # Collections (library.py): the operator's archive switch, and move/copy with lineage. This is
    # the route that may move an APPROVED asset or land an approved copy — the agent's tool can't.
    class Archive(BaseModel):
        archived: bool = True

    class Collect(BaseModel):
        asset_ids: list[int] = Field(min_length=1, max_length=2000)  # a whole campaign is ~1k assets
        mode: Literal["move", "copy"] = "move"
        lineage: bool = True
        dry_run: bool = True

    @router.post("/campaigns/{campaign_id}/archive")
    def _archive(campaign_id: int, body: Archive) -> JSONResponse:
        try:
            c = store.set_archived(campaign_id, body.archived)
        except ValueError as e:
            raise HTTPException(404, str(e)) from None
        except Exception as e:  # noqa: BLE001 — e.g. a locked database: a clear 500, details in the log
            log.exception("[campaign] archiving campaign %s failed", campaign_id)
            raise HTTPException(500, f"archive failed ({type(e).__name__}) — see the agent log") from None
        if emit:
            try:
                emit("campaign_changed", {"campaign_id": c["id"], "status": c["status"]})
            except Exception:  # noqa: BLE001 — the bus is chrome
                pass
        return JSONResponse({"campaign": {"id": c["id"], "name": c["name"], "status": c["status"]}})

    @router.post("/campaigns/{campaign_id}/collect")
    def _collect(campaign_id: int, body: Collect) -> JSONResponse:  # sync: a copy copies files
        from . import library

        if store.get_campaign(campaign_id) is None:
            raise HTTPException(404, "no such campaign")
        try:
            if body.dry_run:
                out = library.plan(body.asset_ids, campaign_id, mode=body.mode, lineage=body.lineage, operator=True)
            else:
                out = library.run(body.asset_ids, campaign_id, mode=body.mode, lineage=body.lineage, operator=True)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        except OSError as e:  # disk full, a permission — a copy rolls its files back first
            log.exception("[campaign] collect into campaign %s failed", campaign_id)
            raise HTTPException(
                500, f"collect failed ({type(e).__name__}) — nothing was changed; see the agent log"
            ) from None
        except Exception as e:  # noqa: BLE001 — e.g. a locked database: a clear 500, details in the log
            log.exception("[campaign] collect into campaign %s failed", campaign_id)
            raise HTTPException(500, f"collect failed ({type(e).__name__}) — see the agent log") from None
        if emit and not body.dry_run:
            try:
                emit("campaign_changed", {"campaign_id": campaign_id, "collected": len(out.get("done") or [])})
            except Exception:  # noqa: BLE001 — the bus is chrome
                pass
        return JSONResponse({**out, "dry_run": body.dry_run})

    @router.get("/campaigns/{campaign_id}/assets")
    def _assets(campaign_id: int) -> JSONResponse:
        if store.get_campaign(campaign_id) is None:
            raise HTTPException(404, "no such campaign")
        return JSONResponse(
            {
                "lanes": [
                    {"id": ln.get("id"), "name": ln.get("name") or ""}
                    for ln in store.lanes(campaign_id)
                    if isinstance(ln, dict) and ln.get("id")
                ],
                "assets": _with_notes(campaign_id, [_safe_public(a) for a in store.list_assets(campaign_id)]),
                "statuses": list(store.ASSET_STATUSES),
            }
        )

    @router.get("/file/{asset_id}")
    def _file(asset_id: int):
        a = store.get_asset(asset_id)
        if a is None or not a.get("path"):
            raise HTTPException(404, "no file for this asset")
        from pathlib import Path

        # Resolve ONCE and serve exactly what was checked — no second resolution in between.
        try:
            p = Path(a["path"]).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            p = None
        if p is None or not paths.is_contained(p):
            # Either missing, or outside the media root (a traversal / symlink escape).
            raise HTTPException(403, "file is outside the campaign media directory or missing")
        media = MEDIA_TYPES.get(p.suffix.lower())
        if media is None:
            return FileResponse(
                p,
                media_type="application/octet-stream",
                filename=p.name,  # Content-Disposition: attachment
                headers=SAFE_HEADERS,
            )
        return FileResponse(p, media_type=media, headers=SAFE_HEADERS)

    # "Open in new tab": a 15-minute signed link to this asset's file (openlink.py), for a tab
    # that has no bearer. Gated (under /api), so only the operator can mint one. Only servable
    # media — an image or video the gallery would show — never an opaque download.
    @router.post("/assets/{asset_id}/open-link")
    def _open_link(asset_id: int) -> JSONResponse:
        from . import openlink

        a = store.get_asset(asset_id) if 0 < asset_id < 2**63 else None
        p = openlink.resolve(a.get("path") or "") if a and not store.is_pruned(a) else None
        if p is None:
            raise HTTPException(404, "no file for this asset (missing, pruned or outside the media directory)")
        if p.suffix.lower() not in MEDIA_TYPES:
            raise HTTPException(415, "only images and videos open in a new tab")
        return JSONResponse(openlink.mint(asset_id, p))

    @router.post("/assets/{asset_id}/review")
    def _review(asset_id: int, body: Review) -> JSONResponse:
        try:
            a = store.review(asset_id, body.decision, body.note, body.superseded_by)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        if emit:
            try:
                emit("asset_reviewed", {"campaign_id": a["campaign_id"], "asset_id": a["id"], "status": a["status"]})
            except Exception:  # noqa: BLE001 — the bus is chrome
                pass
        return JSONResponse({"asset": _safe_public(a) or {"id": a.get("id"), "status": a.get("status")}})

    # Notes pinned to a moment (notes.py). Writing, accepting, reopening and removing one is the
    # operator's and lives ONLY here; the agent's tools can read a note and answer it.
    class NewNote(BaseModel):
        text: str = Field(min_length=1, max_length=1000)
        at_s: float | None = None
        x: float | None = None
        y: float | None = None

    class NoteChange(BaseModel):
        action: Literal["edit", "accept", "reopen"]
        text: str = Field(default="", max_length=1000)

    def _public_note(n: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "id", "asset_id", "at_s", "x", "y", "text", "state", "created", "updated",
            "answer", "answered_at", "answer_asset_id", "answer_at_s",
        )  # fmt: skip
        return {k: n.get(k) for k in keys} | {w: bool(n.get(f"{w}_path")) for w in ("before", "after")}

    def _note_changed(n: dict[str, Any]) -> None:
        if emit and n["state"] != "draft":  # a draft is nobody's business but the operator's
            try:
                emit("note_changed", {k: n[k] for k in ("campaign_id", "asset_id", "state")} | {"note_id": n["id"]})
            except Exception:  # noqa: BLE001 — the bus is chrome
                pass

    def _note_or_404(note_id: int) -> dict[str, Any]:
        from . import notes

        n = notes.get(note_id) if 0 < note_id < 2**63 else None
        if n is None:
            raise HTTPException(404, "no such note")
        return n

    @router.get("/assets/{asset_id}/notes")
    def _notes(asset_id: int) -> JSONResponse:
        from . import notes

        if not 0 < asset_id < 2**63 or store.get_asset(asset_id) is None:
            raise HTTPException(404, "no such asset")
        return JSONResponse({"notes": [_public_note(n) for n in notes.listing(asset_id=asset_id, drafts=True)]})

    @router.post("/assets/{asset_id}/notes")
    def _note_add(asset_id: int, body: NewNote) -> JSONResponse:  # sync: it saves the frame
        from . import notes

        if not 0 < asset_id < 2**63 or store.get_asset(asset_id) is None:
            raise HTTPException(404, "no such asset")
        try:
            n = notes.add(asset_id, body.text, body.at_s, body.x, body.y)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        _note_changed(n)
        return JSONResponse({"note": _public_note(n)})

    @router.post("/assets/{asset_id}/notes/send")
    def _notes_send(asset_id: int) -> JSONResponse:
        from . import notes

        if not 0 < asset_id < 2**63 or store.get_asset(asset_id) is None:
            raise HTTPException(404, "no such asset")
        try:
            a, sent = notes.send(asset_id)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        if emit:
            try:
                emit("asset_reviewed", {"campaign_id": a["campaign_id"], "asset_id": a["id"], "status": a["status"]})
            except Exception:  # noqa: BLE001 — the bus is chrome
                pass
        return JSONResponse({"asset": _safe_public(a) or {"id": a["id"], "status": a["status"]}, "sent": sent})

    @router.post("/notes/{note_id}")
    def _note_change(note_id: int, body: NoteChange) -> JSONResponse:
        from . import notes

        _note_or_404(note_id)
        try:
            if body.action == "edit":
                n = notes.edit(note_id, body.text)
            elif body.action == "accept":
                n = notes.accept(note_id)
            else:
                n = notes.reopen(note_id, body.text)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        _note_changed(n)
        return JSONResponse({"note": _public_note(n)})

    @router.delete("/notes/{note_id}")
    def _note_remove(note_id: int) -> JSONResponse:
        from . import notes

        _note_or_404(note_id)
        try:
            notes.remove(note_id)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return JSONResponse({"removed": note_id})

    @router.get("/notes/{note_id}/frame/{which}")
    def _note_frame(note_id: int, which: Literal["before", "after"]):
        raw = _note_or_404(note_id).get(f"{which}_path") or ""
        if not raw or not paths.is_contained(raw):
            raise HTTPException(404, "no picture for this note")
        return FileResponse(raw, media_type="image/jpeg", headers=SAFE_HEADERS)

    # Earlier notes (lessons.py): what the agent is shown from past assets. Only the operator turns one off.
    class EarlierChange(BaseModel):
        off: bool

    def _public_earlier(e: dict[str, Any]) -> dict[str, Any]:
        return {k: e[k] for k in ("key", "said", "did", "when", "kind", "lane", "times", "approved", "off")}

    @router.get("/earlier-notes")
    def _earlier_notes() -> JSONResponse:
        from . import lessons

        return JSONResponse({"notes": [_public_earlier(e) for e in lessons.listing()]})

    @router.post("/earlier-notes/{key}")
    def _earlier_turn(key: str, body: EarlierChange) -> JSONResponse:
        from . import lessons

        try:
            return JSONResponse({"note": _public_earlier(lessons.turn(key, body.off))})
        except ValueError as e:
            raise HTTPException(404, str(e)) from None

    # Retention (retention.py): the last scheduled report, a fresh dry run, and the operator's
    # own real run — which works whatever retention_mode says (the operator IS the authority the
    # mode stands in for). Never touches an approved or ready-for-review asset. Sync routes: the
    # plan stats every file and the prune unlinks, so they run on FastAPI's threadpool.
    class Prune(BaseModel):
        dry_run: bool = True
        campaign_id: int = 0

    @router.get("/retention")
    def _retention(campaign_id: int = 0) -> JSONResponse:
        from . import retention

        try:
            return JSONResponse({"last": retention.last_report(), "plan": retention.plan(campaign_id=campaign_id)})
        except Exception:  # noqa: BLE001 — say so plainly; the details are in the log
            log.exception("[campaign] retention plan failed")
            raise HTTPException(500, "the retention plan failed — see the agent log") from None

    @router.post("/retention/prune")
    def _prune(body: Prune) -> JSONResponse:
        from . import retention

        try:
            if body.dry_run:
                return JSONResponse({**retention.plan(campaign_id=body.campaign_id), "dry_run": True})
            report = retention.execute(campaign_id=body.campaign_id)
        except Exception as e:  # noqa: BLE001 — a failed plan (e.g. unreadable job records) deletes nothing
            log.exception("[campaign] retention prune failed")
            raise HTTPException(
                500, f"prune failed ({type(e).__name__}) — nothing further was deleted; see the agent log"
            ) from None
        if emit:
            try:
                emit("campaign_changed", {"campaign_id": body.campaign_id, "pruned": len(report["done"])})
            except Exception:  # noqa: BLE001 — the bus is chrome
                pass
        return JSONResponse(report)

    # Video jobs (campaign_produce_video): progress + gates + where the files are, for a
    # dashboard or an API caller polling a job it started. Files download through /file/{id}.
    @router.get("/videos")
    def _videos() -> JSONResponse:
        from . import produce

        # A malformed record is skipped (and logged) rather than 500-ing the whole listing.
        jobs = []
        for j in produce.list_jobs(50):
            try:
                if not isinstance(j, dict) or not j.get("id"):
                    raise ValueError("no id")
                jobs.append(_public_job(j))
            except Exception as e:  # noqa: BLE001 — one bad record never takes the listing down
                log.warning("[campaign] skipping a malformed video job record: %s", e)
        return JSONResponse({"jobs": jobs})

    @router.get("/videos/{job_id}")
    def _video(job_id: str) -> JSONResponse:
        from . import produce

        job = produce.load(job_id)
        if job is None:
            raise HTTPException(404, "no such video job")
        try:
            return JSONResponse(_public_job(job))
        except Exception as e:  # noqa: BLE001
            # The same record the listing skips: a client-visible 422, never a server error.
            log.warning("[campaign] video job %s is malformed: %s", job_id, e)
            raise HTTPException(422, "this video job's record is malformed") from None

    def _public_job(job: dict[str, Any]) -> dict[str, Any]:
        from . import produce

        d = job.get("delivery") or {}
        return {
            "id": job.get("id", ""),
            "title": (job.get("inputs") or {}).get("title", ""),
            "status": job.get("status", "unknown"),
            "stage": job.get("stage"),
            "progress": produce.progress(job),
            "attempt": job.get("attempt", 0),
            "gates": job.get("gates") or [],
            "reasons": job.get("reasons") or [],
            "assets": d.get("assets") or {},
            # Only integer asset ids make a /file/{id} URL (that route takes an int).
            "downloads": {
                k: f"/api/plugins/campaign/file/{int(aid)}"
                for k, aid in (d.get("assets") or {}).items()
                if (isinstance(aid, int) and not isinstance(aid, bool))
                or (isinstance(aid, str) and aid.isascii() and aid.isdigit())
            },
            "links": d.get("links") or {},
            "created": job.get("created"),
            "updated": job.get("updated"),
        }

    return router

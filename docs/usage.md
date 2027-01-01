# Using it

The day-to-day loop: plan, produce, review. Every tool is in the [tools reference](tools.md);
this page is the tour.

## The loop

1. **Plan.** Ask *"Plan a launch campaign for <product> at <url>"*. The `campaign-planning`
   skill turns the brief into a plan (`campaign_create`, `campaign_lane`, `campaign_asset_add`,
   `campaign_milestone`, `campaign_decision`). `campaign_status` shows what is blocked on the
   operator and what is on the agent.
2. **Produce.** Ask it to *"produce the agent-owned assets"*. That goes to the
   `campaign_producer` subagent, which scripts and records takes ([Shot scripts](shot-scripts.md)),
   renders cuts and cards, and self-checks each one (the `asset-review` skill) before marking it
   `ready_for_review`. For a launch video see [Montages and branding](montages-and-branding.md);
   for a one-line request like "make a 60-second 2K walkthrough" see
   [Videos from a request](videos-from-a-request.md).
3. **Review.** Open the **Campaign Studio** rail view. Approve, or [pin notes](#review-a-clip) to what
   should change and send them back. Only the operator approves: there is no agent tool for it.
4. **Keep.** Approved media is never pruned and, with the archive on, is backed up to
   protoContent. See [Media and backup](media-and-backup.md).

## The gallery

<p align="center">
  <img src="assets/gallery.webp" alt="The gallery: clips and a still as cards with status, age, size and dimensions, a line saying two answers are waiting, and the Approve, Review and Copy path buttons" width="100%">
</p>

- **Gallery** — one console view, for browsing: every clip/GIF/still/card of a campaign,
  with status, size, dimensions, and the operator-only **Approve** and **Review…** buttons.
  Superseded takes are hidden (a **Show superseded** toggle brings them back, dimmed); an
  approved asset has a **Supersede…** button, the only way it can be retired.
  An image has the chat's hover buttons: **Download**, **View fullscreen** and **Open in new
  tab**. The last one opens a 15-minute signed link to that one file
  (`/plugins/campaign/open/<id>?exp=…&sig=…`, public, minted only by the gated
  `POST /api/plugins/campaign/assets/<id>/open-link`). In the desktop app it opens in the system
  browser. A re-render or a deleted `<data_dir>/open-link.key` revokes outstanding links.
  Every card says **when the clip was made** ("12 min ago"; hover for the local date and time):
  the shot/render folder stamp (`YYYYMMDD-HHMMSS`, UTC), else the file's mtime — a render also
  names its source take's time. Sorted **newest first** by default (oldest first / asset # too),
  and the retake chain reads by time ("Superseded by #42 · 3 min later", "Replaces #41 · …").
  The assets API carries `created_at` / `updated_at` (the row), `made_at` + `made_from`
  (`stamp` | `mtime`) and `take_at`.

<p align="center">
  <img src="assets/card-actions.webp" alt="An image card's hover buttons: Download, View fullscreen and Open in new tab" width="300">
</p>

**View fullscreen** opens the chat's image viewer over the gallery:

<p align="center">
  <img src="assets/lightbox.webp" alt="The fullscreen image viewer open over the gallery, showing one still at full size with a close button" width="100%">
</p>

The gallery is a plugin view at `/plugins/campaign/view`; its data comes from the gated routes in
the [HTTP API reference](api.md).

## Review a clip

**Review…** on a card, or a click on its preview, opens the clip with its notes beside it.

<p align="center">
  <img src="assets/review.webp" alt="The review screen: a clip paused at one moment, its timeline with note markers, and beside it a note with before and after frames, what was done, and the Looks right and Reopen buttons" width="100%">
</p>

1. Pause where something should change, press **Add note**, and click the spot. **No spot** makes it about
   the moment, or the whole clip.
2. Saved notes are drafts. Close the screen and they're still there; the agent sees none of them.
3. **Send notes back** gives the agent all of them at once and marks the clip rejected.

When the next version is up for review, the card says how many answers there are to look at. Each shows
your note, the frame before and after, and what was done. **Looks right** closes it. **Reopen** makes it a
draft again, to send back with any new ones. While you have drafts on a clip the agent
can't retire it, and it's told only that you haven't finished. It can't offer a version for review while a note about
it, or about the one before it, is unanswered.

Keys: Space or K plays, the left and right arrows move a second (5 with Shift), `,` and `.` move a frame, N adds a
note, `[` and `]` go through the notes, Esc closes. While you place a note, the arrows move the pin and
Enter drops it.

**Earlier notes**, at the top of the gallery, lists [what the agent is shown](#earlier-notes) from past
clips, with a switch for each.

## Skills and the producer

Six skills ship in `skills/`: `campaign-planning` (a brief → a plan), `viral-clip-craft` (clips that hold attention), `shot-scripting` (robust
shot scripts), `asset-review` (the self-check before `ready_for_review`), `montage-editing`
(plan, storyboard and cut a montage) and `produce-walkthrough-video` (a finished video from a
plain request). The `campaign_producer` subagent and its tool allowlist are described in the
[tools reference](tools.md#the-producer-subagent).

### Keeping the agent's context small

Production is noisy: a take, a look, a fix, a re-take, a render, another look. Done in the
operator's chat thread, every one of those replies stays in its context — a night of
one agent's takes grew one thread from 64k to 478k prompt tokens (issue #48). The skills say
how to keep it small, and the tools are built for it:

- **One asset per `task(campaign_producer)`.** The lead thread hands the producer one asset id
  and gets back ids and paths; the take/look/fix loop lives and ends in the subagent's context.
- **Save a script once, iterate by id.** `campaign_script_save` once, then
  `campaign_shoot(script_id=…, overrides=…)`: a step number fixes a step, a top-level key
  (`base_url`, `color_scheme`) points the same script at another sandbox or theme. Resending the
  YAML for a one-line change is what filled the thread.
- **One 12-frame contact sheet per review pass** (`campaign_view(…, frames=12)` or one
  `every_s` page), plus `around=` each cut — not page after page of 1-second sheets.
- **A fresh session per clip.** `campaign_sandbox_reset` clears the sandbox console the script
  records (its chats, artifacts, goals) before the next take, instead of a hand-written
  `browser_eval` snippet.
- **Short replies.** `campaign_shoot` / `campaign_render` / `campaign_video_status` reply with
  ids, one directory, the numbers and the next call; the full logs stay on the asset
  (`campaign_asset`) or the job (`verbose=true`).

## Must-haves

Say what a clip has to be and it becomes a list the finished file is held to: *"vertical, under 30
seconds, says 'Doors open at 7', and ends on the new row in the board"*. Each asset keeps its own
`must_have` lines, and every take and cut made from it follows them, including the final cut of a video
job. A still, a poster or a GIF made beside a clip doesn't, but one made from an asset planned as a still
or a GIF does. A montage you join from separate clips needs its own list.

- **Measured:** a pixel size (`1080x1920`), a shape (`9:16`), a length (`12 seconds`, `under 30 s`,
  `15-20 s`, `about 20 seconds`), a frame rate (`60 fps`), and words in quotes that are one of the
  clip's captions. Keep one thing to a line: a line that says two is not measured.
- **Answered:** everything else. The agent looks at the file and says where it can be seen.

The agent can't mark an asset ready while a line is wrong or unanswered, and a new file has to be
answered again. `campaign_asset` shows where each line stands. You can approve anything you like.

## Earlier notes

What you said about one clip is there for the next. When the agent plans an asset, it's shown up to five
of your earlier notes that fit: the same kind and channel first, then the ones you've said most often.
Each has what was done about it. They come from notes the agent has answered, and from assets you
rejected that were then replaced, in every campaign. Notes on clips aren't shown for stills and cards,
or the reverse.

When you make the same point again, the agent can mark it as a repeat, and the list says how many times
you've said it. If one no longer holds, turn it off under **Earlier notes** at the top of the gallery.

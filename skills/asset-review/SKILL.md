---
name: asset-review
description: >-
  Use before marking any Campaign Studio asset ready_for_review — the self-check that a clip,
  GIF, still or card is legible at half size, shows nothing secret, fits its hard limit, and
  loops cleanly, plays as one continuous run with no missing action, and ends on the result in
  its own view — and when an operator rejects one. Triggers: "is it ready", "mark it ready",
  "check the render", "review the assets", "the operator rejected", "why was it rejected".
tools: [campaign_pacing, campaign_view, campaign_assets, campaign_asset, campaign_asset_update, campaign_render, campaign_shoot, campaign_limits, campaign_status, campaign_notes, campaign_note_answer]
---

# Self-check before ready_for_review

The operator's review is the last gate, not the first. Hand them only things you'd ship.
`campaign_asset_update(id, status="ready_for_review")` refuses a missing file or a broken hard
limit; everything below is on you.

## Measure the pacing, read the master line

Every render reply carries a `pacing:` line and a `master` line; `campaign_pacing(asset_id)` gives
the full report: first action, longest quiet span, change cadence, each caption's reading speed,
bookend share, length against the channel, the weakest 2 s beside the strongest, and the captions
alone in order. Deal with each warn, or say in the ready note why you kept it, such as a held frame
while a reply is read. A clip HELD by pacing is refused for review until it's fixed or kept with
`keep_pacing='<why>'`. A `⚠ master:` line (not Rec.709, an irregular frame cadence, audio out of
sync) means re-render, not ship. With a bed, check the `audio:` line: about -14 LUFS, under -1
dBTP, the licence and credit named. Clean stills don't prove a clip is worth watching; see
`viral-clip-craft`.

## Hold it to its must-haves

`campaign_asset(id)` lists them: ✓ met, ✗ not so, ? not answered. Size, length and frame rate are
measured. For the rest, look at the file, then say where each can be seen:
`campaign_asset_update(id, must_have_answers={2: "at 0:11, top right of the board"})`. Answer only
what you saw in this file, and answer again after a re-render. One that isn't so means fixing the
clip. Change the list only when the operator changes what they want.

## Look first — with `campaign_view`, never from the path

You can only review what you have SEEN. `campaign_view` returns the picture to you; a file path
or a render report is not a review. Before `ready_for_review` you must have viewed:

- **every still** of the take — `campaign_view(campaign_id, asset_id=<still id>)` for each
  (the take's stills are listed in `campaign_assets` with `kind=still`), plus every card and
  poster you're handing over;
- **the clip's flow: ONE 12-frame contact sheet per review pass** —
  `campaign_view(campaign_id, asset_id=<clip id>, frames=12)` over the whole clip, or with
  `start`/`end` (seconds or marks) over just the action so the 12 frames land where things
  happen. Every image you view stays in the conversation, so a pass is one sheet, not page
  after page of 1-second sheets. Only where that sheet shows a possible gap (something appears
  "already done" between two tiles), look closer at THAT span: `every_s=1` with `start`/`end`
  around it (one page). Use `frames=3` (with `start`/`end`) for full-size frames when text must
  be read;
- **both sides of every cut** — `around=<mark>` on the take for each mark you trimmed or
  speed-ramped at (`around` also takes seconds in the rendered file), so a jump never lands on
  a half-drawn dialog, a spinner, or a frame with something private in it.

At most 3 images come back per call. A re-render is a new review pass: one new sheet, plus
`around=` the cuts you changed — not the whole set again. If `campaign_view`
says vision isn't available, you have NOT reviewed the asset: say so in the ready note and ask
the operator to look in the gallery.

## What to check in every image

1. **Legible at 50% scale.** People watch in a feed, small. Squint at it half-size: can you
   read the one thing the clip is about? `campaign_view(…, max_side=640)` shows you roughly
   that size. If not: crop to the region in the render, record a larger viewport, or zoom the
   app before the take — not "it's fine full-screen".
   **And crisp at 100 %.** A whole frame wider than 2048 px (a 2560×1440 or 3840×2160 master)
   always comes back downscaled, so check the smallest text — the caption bar, a corner badge —
   with a crop in source pixels: `campaign_view(…, around=<mark>, crop={"x": 0, "y": 1240,
   "width": 1280, "height": 200})`. The reply says "shown at 100 %" when it is. Keep each crop's
   long side to ~1500 px (split a full-width strip into two crops); a crop outside the frame is
   refused.
2. **Nothing secret on screen.** Read every line of text in frame, including text drawn on
   a canvas or in a terminal pane (redaction only rewrites the page's DOM text — it can't touch
   canvas/terminal text): home paths with a real username (`/Users/<name>`, `C:\Users\…`),
   emails, usernames and handles, API keys, tokens, `.env` values, internal hostnames and IPs,
   other people's data, notification toasts, a browser profile name. Check EVERY still and both
   sides of every cut. Found something → fix the script's `redact`/`mask` (or the terminal's
   contents) and re-shoot; never "it's only a frame".
3. **No clutter.** Stray toasts, open menus, devtools, debug banners, empty states, a half-loaded
   page or a spinner at a cut, the pointer parked on the text.
4. **The right theme.** The `color_scheme` the plan asks for, the brand's look on cards, and no
   mixed light/dark panels.
5. **Under its hard limit.** The render report states size and dims and flags violations.
   `campaign_limits` is the table. Over → re-render with a tighter cut, a speed ramp over dead
   time, a crop, or a smaller width — never by dropping the limit.
6. **Loops cleanly (GIFs).** The last frame should lead back into the first: end on a held
   result frame that's close to the opening, or cut so the loop point is a natural pause.
7. **Starts on the action.** No blank page / loading spinner at the head — trim to the first
   mark. No dead air in the middle — speed-ramp it (≤4×, eased, only where nothing new
   appears) — never cut it out. Ends on a ~2.5 s hold on the result.
8. **Continuous — no missing action.** Operator feedback on real clips: *"too many cut frames,
   missing chunks of action."* Across the sheet's frames, the action must play through from its
   start to its result with no jump: nothing appears "already done" between two frames. Every
   new UI element (a panel opening, a row landing, a status change, streamed text) is visible
   for **≥ 0.5 s** — if it flashes past inside a speed ramp, end the ramp before it and
   re-render. Fix by re-rendering with a gentler/narrower ramp (≤4× over dead time only) or a
   longer clip, never by accepting the gap. A ramp that lurches in or out (the report's
   "starts and stops abruptly" warning) → re-render it with `ease: true`.
   Cut from a FAILED take (its source asset's note says `FAILED at step N`)? Check the last
   seconds before its `end`: nothing of the failing step — a hung spinner, an error toast —
   may be in frame.
   For a montage, run this per beat on its source take; the `montage-editing` skill covers
   the cut itself (pacing, transitions, cards).
9. **The result, in its own view.** Operator feedback: *"we can't see the note view, only the
   chat screen, so we don't see the note being added."* The **final ~2 s** must show the result
   where it lives — the panel, board, document, rail view or terminal it landed in — not a
   "Done" message in the chat/command surface. Ideally the view is on screen the whole time so
   the viewer watches the result arrive. If the view isn't in frame, the take is wrong: fix the
   script (open the view first, dock it beside the input; see the shot-scripting skill), not
   the render.
10. **Matches the spec and the plan's do-not list.** One idea, the lane's pitch, nothing the
   do-not list rules out (fabricated numbers, real user data).
11. **Deserves to ship.** The questions from Cinetic Studio's review table, answered honestly:
   - *First impression*: could the opening sell any other app? Start on a promise only this
     product makes.
   - *Silent story*: muted, does the viewer remember the product's purpose, or only the demo data?
   - *Small change*: does the viewer see what the action changed, or only that something happened?
   - *Pace*: does every part finish before the next starts? Start the next action under the read.
   - *Sound*: does the bed stay at one intensity the whole way? Pick one with a rest and a real ending.
   - *Finish*: a clean, still last second, the sound decaying, nothing drifting in.
   A "no" is a fix before ready, or a sentence in the ready note.

Then mark it ready, and say in one line what the operator is approving, where it ships, and
which images you viewed (still ids, frames, cuts).

## When the operator sends it back

What they want changed is in their notes on moments (below); an older rejection has one note in
`campaign_assets` (`Review: …`). The asset shows under "on the agent" in `campaign_status`. Treat it as the spec for the next take: fix the script or
render, produce a NEW asset, and mark that ready. Don't argue with the note in the asset; if
you think it's wrong, ask in chat.

**Notes on moments.** `campaign_notes(campaign_id)` lists what the operator marked, each with its time,
spot and picture. Look at every picture first, then fix them in one pass. Find each fixed moment in the
new file with `campaign_view`, then answer one by one:
`campaign_note_answer(note_id, did="…", asset_id=<new>, at=<second it shows>)`. The operator sees your
frame beside theirs, so pick the one that shows the fix. If you didn't make a change, say why and leave
`asset_id` out. Until all are answered, neither asset can move: the new one to review, the old one to
superseded.

## Retiring a take a retake replaced

Statuses: planned → scripted → captured → rendered → ready_for_review → approved | rejected
(those two are the operator's), plus **superseded**. When a new asset replaces an old take
that is still in play (rendered, ready_for_review, rejected, …), retire the old one —
don't move it back to `rendered`, and don't leave it in the operator's queue:

`campaign_asset_update(old_id, status="superseded", superseded_by=[new_id], notes="retake: <why>")`

It leaves the review queue and the counts, the gallery hides it, and montages/storyboards
refuse it (naming the replacement). An APPROVED asset can't be superseded by you — tell the
operator the new take is ready and that they can retire the old one with the gallery's
Supersede button.

The gallery stamps every card with when its file was made (newest first), so "the 20:43 take"
or "the one from 3 min ago" is how the operator will point at a clip — match it by asset id
and shot/render folder stamp, not by title.

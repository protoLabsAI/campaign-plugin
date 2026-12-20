---
name: viral-clip-craft
description: >-
  Use before planning, shooting or cutting any short clip meant to hold a stranger's attention in
  a feed — a launch teaser, a demo for social, a Reel, a Short. The craft rules that turned rejected
  clips into watchable ones: one job, action in the first seconds, a visible cause for every
  change, zooms, readable replies, captions timed from frames, short bookends, sound off, a
  licensed music bed, and measuring pacing. Triggers: "viral", "make it pop", "too boring", "punchy clip", "social clip",
  "teaser", "reel", "short", "hook", "pacing", "keep people watching", "auto-zoom", "punch-in".
tools: [campaign_render, campaign_pacing, campaign_score, campaign_view, campaign_shoot, campaign_script_save, campaign_montage, campaign_asset_add, campaign_asset_update]
---

# Clips people keep watching

**Nothing guarantees virality.** This skill makes a clip clear and watchable; reach depends on the
audience, the idea and the platform. Never promise views, and never state a number you didn't
measure.

**How far to trust the numbers.** Netflix's adult limits, 20 characters a second and 42 characters
a line, come from its official Timed Text Style Guide. Wistia reports that videos under a minute
average 52% engagement. Nearly every other number here is vendor-grade guidance that sources
disagree on, or an operator's review of real clips. Treat them as starting defaults, and let the
retention curves of your own posts overrule them.

## Before you shoot

1. **One job per clip.** One real thing a real person does. If the caption needs "and", it's two clips.
2. **Payoff first.** Decide the final frame, then work backward. The viewer should see the result
   land, in the view it lands in.
3. **Sketch three openings, keep the most specific.** Open on the outcome, on an action already
   under way, or on a detail of the input that becomes the whole picture. The first two seconds
   should show a change only this product could show; a setup sentence on a bare screen is the
   most expensive opening there is. (From Cinetic Studio's direction notes.)
4. **Check what fits on screen.** At the capture size, confirm the action's title, its control and
   its landing spot all fit. If a kept card lands below the fold, change the data or the flow.
   A sticky header can make scrolling worse: try it before planning around it.
5. **Capture bigger UI, don't zoom later.** A smaller viewport at an integer scale gives larger,
   sharper text for free: **1280×800 at device scale 2** gives 2560×1600. Measure that the layout
   hasn't collapsed to its narrow mode first.
6. **Rehearse on demo data.** Run the exact steps once at the exact viewport. Rehearsal finds the
   redraw that cancels a drag, a below-the-fold landing, and timing that won't work.
7. **Order actions around the app.** If a save redraws the view 6 s later, drags go first. Give
   the view a moment after load before the first drag.

## In the take

- **A visible cause for every change.** Point, pause about 0.4 s on the control so it can be seen,
  then click or drag. **No hotkeys**: a viewer can't see a keypress, so rows just vanish.
  `campaign_script_save` warns on them; `allow_keyboard: true` is only for clips about the keyboard.
- **Something visibly changes every 2–5 s.** Sources range from 1 to 45 s; 2–5 is the working
  default for screen action. A deliberate reading hold is the exception.
- **Hold each result long enough to register**, about 1 s, unless the next action reveals it.
- **Give each passage a rhythm.** A caption takes 1.2–1.8 s to read; two or three visible changes
  can happen under it. A three-second screen with only a cursor moving, a slow reveal or a drift
  needs another consequence, a cut, or a shorter stay.

## The cut

- **Action within 3 s, no logo first.** Viewers decide early. `bookends: short` removes the intro.
- **Length: name the channel.** `channel` on the render (or montage) output sets the budget pacing
  holds it to: `teaser` 15–30 s (the default), `readme_hero` 8–20, `x` 15–45, `linkedin` and
  `shorts` 15–60, `launch` 20–45 (a montage's default), `walkthrough` 30–180. Sources conflict,
  and a short clip still loses people: Wistia reports viewers of under-a-minute videos watch
  about half. Earn the running time; don't stretch one demonstration.
- **Bookends: `short`** for social (a 300 ms fade to the CTA held 2 s). The default brand bookends
  add about 11 s, which is too much on a 15 s clip.
- **Zoom on what matters.** `zooms: [{start, end, x, y, factor}]`. Screen Studio's auto-zoom follows
  clicks; it publishes no numbers. Working defaults: about 1.2× when the row and its buttons must
  both stay in frame, 1.5–2.5× for one target, up to 4× only if text stays sharp, 0.45 s ease,
  holding about 1.5 s after a click. Zooming every action wears thin: save it for the moments that
  matter, and end on one.
- **Ramp only dead time.** ≤ 4×, eased, never past something new.
- **Caption timing comes from the frames.** Find each event in the raw take, start the caption
  within 0.2 s of it, and **never before it**. Script marks and predicted waits lie. Keep to one
  short plain phrase in the viewer's own words, no tool names, at most 42 characters a line and
  20 a second. `position: top` moves a caption off something it would cover.
- **Replies must be readable.** Budget at least `characters ÷ 20` seconds for what the viewer must
  read, after it finishes arriving. Push in on it with a zoom, stop at the clip's end, and add
  `hold` to freeze the last frame. A long reply can take less if the bold words carry it, but
  don't cut away from it.
- **One place to read.** One short caption at a time, in one position, in the viewer's own words.
  Shorten it before it wraps.
- **End on the payoff**, in its own view, not on a toast or a "Done" message. Leave a clean,
  still last second or so: no drifting pointer, blinking caret or late toast, and let the music
  fade rather than cut.
- **Design for sound off.** Most feeds autoplay muted, and no audio should carry the meaning.
- **Then score it.** A clip that plays with sound deserves a bed (see below).
- **Vertical.** `campaign_montage` with `output: vertical` and a `focus` per beat. Check the
  safe area: the caption keeps left of the action rail and above the bottom strip.

## Score it

Every bed is licensed, credited and in the library first (`campaign_score`):

1. `campaign_score(action="suggest", prefer="<mood tags>", campaign_id=<id>)` searches the bundled
   catalog of CC0 / CC BY / public-domain music offline and skips what this campaign already
   used, so a series doesn't repeat itself. Each result has an editing idea.
2. Download two musically different candidates from their source pages (the browser), recheck
   each page's terms, and book them: `campaign_score(action="add", title=<catalog title>,
   file=<local path>)`.
3. Render the same cut with each (`audio: {bed: <id>}`) and compare them at the same level. Listen
   for a rest where the pointer can land, an accent for the change and a real ending. Pick by the
   picture; `start_s` moves the in-point so the accent lands on the change.
4. The render normalises the bed to -14 LUFS; `gain_db: -6` or so keeps it under a future voiceover.
5. Put `campaign_score(action="credits", campaign_id=<id>)` in the post description for CC BY music.

## Check it

1. `campaign_pacing(asset_id)` on every cut (every render reply already has its line). A warn is a
   thing to look at, not a verdict: a held frame while a reply is read is a fair reason to keep
   one. Watch the **weakest 2 s beside the strongest** at full speed: cut where the viewer has
   already understood the shot, or start the next action under it. **Read the script alone** (the
   captions in order): could a viewer explain the product from those words?
   A clip **held** by pacing (10 s with nothing changing, a caption up 10 s, twice the channel's
   length …) can't go to review until you fix it or keep it with `keep_pacing='<why>'`. Fix it
   first; keeping is for a real reason, such as a long reply being read.
2. Walk the clip with `campaign_view`, then do the `asset-review` self-check.
3. **Stills aren't pacing.** Clean frames can still make a boring clip. If you can't watch it in
   real time, say so, and ask the operator to.
4. **In a series, swap the names.** If another product's name would fit this clip's copy, opening
   and ending, it isn't this product's clip yet: change the argument or the strongest movement.
5. After posting, **read the real retention curve**, especially the first 3 s and where it
   drops, and feed that into the next clip. It beats every number in this skill.

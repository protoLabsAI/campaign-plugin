# Changelog

## Unreleased

## 0.12.0

- **A swapped file is checked again (#83).** Giving an asset that is up for review another file used to
  skip every check. If the new file doesn't pass them, the asset goes back to `rendered`, and the reply
  says so.
- **Earlier notes (#81).** When the agent plans an asset it's shown up to five of the operator's earlier
  notes that fit, with what was done about each: same kind and channel first, then the ones said most
  often. They come from answered notes and from rejected assets that were replaced, in any campaign.
  `campaign_note_answer(same_as="n12")` counts a repeat. The operator can turn one off under
  **Earlier notes** in the gallery.
- **Notes pinned to a moment (#80).** **Review…** on a card opens the clip with its notes beside it.
  Pause, press **Add note**, click the spot. Notes wait as drafts until **Send notes back**, which
  replaces **Reject…**. The next version shows each answer with the frame before and after. A note holds a time, a spot in the frame, the
  text and a picture of that frame. The agent reads them with `campaign_notes` and answers each
  with `campaign_note_answer`: what it did, in which asset and where, with a picture of the
  result. The operator accepts it or reopens it. An asset with open notes can't be offered again or
  retired by the agent, and neither can its replacement go to review.
- **Must-haves (#79).** `must_have` on an asset lists what the finished file is held to, one short
  line each. Takes, renders and montages made from it keep the list. Pixel size, shape, length,
  frame rate and quoted captions are measured from the file; every other line needs the agent to
  say where it can be seen (`must_have_answers`). `ready_for_review` is refused until all of them
  are met, and the refusal says what the file is instead. Answers belong to one file, so a new
  render starts unanswered, and a finished video job says which lines hold its cut back. The
  operator can still approve anything.

## 0.11.0

- **Every mp4 is Rec.709 (#72).** The capture encode, renders, bookends and montages convert with
  the BT.709 matrix into limited range and tag the frames and the H.264 header. They used to
  convert with BT.601 and go out untagged, so brand colours shifted in players and after upload.
  Older BT.601 takes convert correctly when re-rendered.
- **A master check on every mp4.** Renders, montages and produced videos are checked from the
  file: progressive H.264, yuv420p, Rec.709 tags in both the H.264 header and the MP4 colour box,
  square pixels, a constant frame cadence, and AAC 48 kHz stereo in sync when there's audio. The
  result is one line in the reply and `meta.master` on the asset, and a self-review gate in
  `campaign_produce_video`. Ported from Cinetic Studio's `review.py` (MIT).
- **60 fps end to end.** A take shot at `fps: 60` renders (and gets its bookends) at 60 fps unless
  the output names an `fps`.
- **A `crf` above 20 warns** that small text may soften.
- **Pacing gate (#67).** Every mp4 render and montage is measured on the way out and keeps the
  report as `meta.pacing`. A clip far past the defaults is HELD: more than 10 s with nothing
  changing, a caption up more than 10 s, nothing changing in the first 6 s, bookends over 40 % of
  the runtime, or twice its channel's length. `ready_for_review` is refused until it's fixed or
  kept with `keep_pacing='<why>'`, and the gallery shows why it was held. Only the agent's move
  is held: the operator can still approve a clip they were shown.
- **Length budgets per channel.** `channel` on a render output (`teaser` by default) or montage
  output (`launch` by default): `readme_hero`, `x`, `linkedin`, `shorts`, `walkthrough` too.
- **The weakest 2 s beside the strongest, and the script alone.** `campaign_pacing` names the
  stretch with the least of the frame moving against the one with the most, leaves a deliberate
  final `hold` out, and lists the captions in order so the words can be read without the picture
  (after Cinetic Studio's tempo review and script rehearsal).
- **Music beds (#19).** `audio: {bed, gain_db, fade_in_ms, fade_out_ms, start_s}` on a render or
  montage output lays a licensed bed under the finished mp4: looped or trimmed to the picture,
  faded, loudness-normalised in two passes to -14 LUFS under -1.5 dBTP, muxed as AAC 48 kHz stereo
  without re-encoding the picture. A render under a byte limit leaves room for it. `meta.audio`
  records the title, licence, source, credit, SHA-256 and the measured loudness.
- **`campaign_score`.** `suggest` searches a bundled catalog of 70 music selections and 57 sound
  sources (CC0, CC BY, public domain; from Cinetic Studio, MIT) offline and skips what the
  campaign already used; `add` books a local recording into the library and refuses one without
  a licence and a source; `list`; `credits` gives a campaign's credit lines. The producer gets it.
- **Skills.** `viral-clip-craft` gains three openings, a rhythm per passage, channel budgets, one
  place to read, a clean ending, "Score it" and the series name-swap; `asset-review` reads the
  master, pacing and audio lines and asks the "deserves to ship" questions; `montage-editing`
  names `channel` and `audio`.
- **Fixes from #75's review.** A produced video's job file is saved through a temp file of its
  own, so the worker thread and a reusing request can't interleave or truncate it; a non-numeric
  montage `transition_duration` is named as a problem instead of raising under the default
  signature transition, and an out-of-range one is clamped where a clip's transition falls back
  to it; the `master` gate is listed in the self-review gates doc.

## 0.10.0

- **`zooms` on `campaign_render`.** `zooms: [{start, end?, x, y, factor, ease?}]` adds eased
  punch-ins to the footage, timed on the source clock or marks and mapped through speed ramps.
  Captions stay fixed while the picture moves. With no `end`, or one at the clip's end, the zoom
  stays in.
- **`hold` on `campaign_render`.** Freezes the final frame so a reply can be read. A caption that
  runs to the clip's end stays up through it.
- **`bookends: short`** on `campaign_render` and `campaign_montage`: no intro, a 300 ms fade to the
  brand CTA card, held 2 s. `brand` remains the default.
- **`campaign_pacing`.** Measures first action, longest quiet span, change cadence, caption
  reading speed, bookend share and length from the file, with pass or warn on each. Thresholds are
  starting defaults. Every mp4 render reports a one-line summary.
- **Caption `position: top`** moves a caption off something it would cover.
- **`campaign_script_save` warns on `press` steps**, since a viewer can't see a keypress. Enter
  right after typing is exempt, and `allow_keyboard: true` turns it off.
- **The producer gets `campaign_asset_add` and `campaign_pacing`**, so it can render a file it's
  handed.
- **New skill: `viral-clip-craft`**, with the evidence behind each rule marked honestly.

## 0.9.2

- **`drag` lands on native HTML5 drag-and-drop.** The pointer settles on the target so
  Chromium fires `dragover` before the release, and the visible pointer now follows the
  whole drag instead of freezing where it started. Kanban-style boards can be recorded with
  real mouse drags.

## 0.9.1

- **Long device-capture takes retain their ending.** Screencast frames are kept at the
  output ticks, preserving the assembled video while avoiding redundant repaint frames.
  The frame budget defaults to 12 GB, capped at half the free disk space at start, with a
  `capture.max_frame_gb` override; dropped-frame notices report the actual budget.

- **Concurrent video requests reuse one worker (#50).** Identical background requests now
  check and register the job atomically, preventing duplicate recordings. Forced requests
  still refuse a running job; preflight and foreground runs do not hold the start lock.

## 0.9.0

- **Timed captions on `campaign_render`.** `captions: [{text, start, end} | {text, at}]` burns
  lower-third captions (accent bar + brand box, heading font, 0.2 s fades) into an mp4 or gif.
  Times are source seconds or marks — the `speed` ramps' clock — mapped through the ramps, so
  captions stay on the action. One at a time; each is held ≥ 1.8 s of output (a squeezed one is
  extended and the reply warns); text wraps to ≤ 2 lines at the clip's width (9:16 keeps to the
  vertical safe area) or is refused. Bookends wrap the captioned clip, so the cards carry none;
  the take is never modified. The asset records `meta.captions` (re-passable) and
  `meta.caption_timing`. See [Captions](docs/montages-and-branding.md#captions).
- **`campaign_render` refuses unknown keys (#51, #55).** A spec key it doesn't know — top level,
  `speed` ramp, `crop` or caption — fails before anything renders, naming the key, the allowed
  set and a likely fix (`'ramps' → did you mean 'speed'?`). Every previously valid key still works.

## 0.8.1

- **Shot scripts can target inline chat app cards.** (#54, closes #53) `frame: {card: …, title: …, nth: …}`
  scrolls a lazy-mounted card into view, waits for its iframe to load within the step's
  timeout, and holds it in view through clicks, typing and slider drags. A title alone
  selects from `section.pl-frame-card`; existing URL and selector frames still work.
  Tall cards allow action scrolling to edge controls without the hold undoing it.

## 0.8.0

Less of the campaign tools' output in the agent's context (#48). One agent's night of takes
grew one chat thread from 64k to 478k prompt tokens (132.5M in all), partly because of these
tools' replies and of how the skills told the agent to use them.

- **`campaign_shoot` / `campaign_render` / `campaign_video_status` reply with a short summary.**
  A take names its asset id, its take dir once (files relative to it), duration, size, marks and
  still ids. A failed take quotes its error once, without Playwright's call log, plus the three
  steps before it and the `overrides={N: …}` call that fixes it. A render names its render dir
  once, one line per output and one line per warning. A video job's status shows one line per
  gate and file under one directory and the last 3 log lines; `verbose=true` shows the whole
  log. The full error, timing log, failure still and render attempts stay on the asset
  (`campaign_asset`). Measured on representative replies: shoot 862 → 622 chars, failed shoot
  with a real Playwright error 1,990 → 931, render 1,340 → 774, video status 2,122 → 1,459.
- **Save a script once, iterate by id.** `campaign_shoot(overrides=…)` now also takes top-level
  settings (`{"base_url": …, "color_scheme": …}`) besides step numbers, so one saved script
  records another sandbox or theme without the YAML being resent. `campaign_script_save` says
  "Unchanged" (and points at overrides) when the same script is saved again, and
  `campaign_script_get(steps="20-30")` shows only the steps being fixed.
- **New `campaign_sandbox_reset`.** It clears a protoAgent sandbox console's chat sessions,
  artifacts and goals (and optionally sets its theme preset) between takes, replacing the
  hand-written `browser_eval` cleanup. It only targets a console a saved script records, uses
  that script's auth, runs in the browser worker, and refuses a non-loopback console, the
  operator's :7870 / :7871 instances and this agent's own console before sending anything.
  The producer subagent has it.
- **Skills keep the main thread small.** One asset per `task(campaign_producer)`, a fresh
  sandbox per clip, one 12-frame contact sheet per review pass (1 s pages only over a span the
  sheet flags), and save-once / iterate-by-id in shot-scripting. See
  [Keeping the agent's context small](docs/usage.md#keeping-the-agents-context-small).

## 0.7.1

- **Deliverables render at crf 16, the capture master's quality.** `campaign_render` defaulted
  to crf 23, the brand bookends and montages to crf 20, and `campaign_produce_video`'s review
  cut to crf 18, so a crisp 2K take was re-encoded softer at every step. Every deliverable mp4
  (render, bookends, the produce review cut, montages) now defaults to crf 16 with libx264
  `-preset slow`, yuv420p and `+faststart`. The bookends wrap a render at that render's own crf.
  An explicit `crf` still wins.
- **A size ceiling no longer degrades a deliverable silently.** A bare `max_bytes` with no
  platform limit only steps CRF up to 20 at full width. If the file is still over, it is kept at
  that quality with a `kept deliverable quality …` warning instead of being pushed to crf 27+.
  It is not a violation. A platform `limit` that caps bytes (GitHub's 10 MB) may still step CRF
  and width or bitrate down to fit, but any step past crf 20 is reported as
  `quality traded to fit …`. The render report's flag is now `⚠ notes:` (it was
  `⚠ continuity:`), since it carries these too. See [Deliverable quality](docs/limits.md#deliverable-quality).

## 0.7.0

- **The producer can open the skills its prompt cites** (#42). `campaign_producer`'s prompt told
  it to follow the shot-scripting, asset-review and montage-editing skills, but core binds a
  subagent only the tools it names, and `load_skill` wasn't one of them. It now has `load_skill`
  and `list_skills`, and the prompt says to `load_skill('<name>')` at the step that names each
  skill. A test checks that every skill the prompt cites exists under `skills/`.
- **`campaign_view` takes a `crop`** (#43). `crop={x, y, width, height}` in source pixels (the
  shape `campaign_render` already takes) cuts out a region before any scaling, so a caption bar
  or a corner badge of a 2560×1440 or 3840×2160 master comes back at 1:1 pixels. With a crop,
  `max_side` defaults to the crop's long side and may go up to 4096; the reply says whether the
  image is shown at 100 % or how far it was scaled. A crop outside the frame is refused with the
  frame's size. Contact sheets of a crop stay bounded at 2048 px. The asset-review skill now
  asks for a 100 % crop of the smallest text.
- **Asset notes and metadata can be read back** (#44). New `campaign_asset(asset_id)` prints one
  asset in full: notes and the operator's review note (untruncated), the asset it was made from
  and the ones made from it (in any campaign), marks, render spec, warnings and the rest of its
  metadata (capped). The producer has it. `campaign_assets` now shows the review note the
  asset-review skill already pointed to, and `notes=true` adds a one-line preview of each
  asset's notes.
- **The wrong-campaign error names the campaign that holds the asset.** `campaign_view`,
  `campaign_shoot`, `campaign_card` and `campaign_asset` now say "no asset #865 in campaign 2 —
  it's in campaign 1 (Name); pass campaign_id=1" instead of only "no asset #865 in campaign 2".

## 0.6.4

- **`campaign_view` can look at an asset that was moved in from another campaign.** Moving assets
  (`campaign_collect` / the gallery's move) leaves each file where it was, so a moved row's file
  sits under the OLD campaign's folder, and `campaign_view` refused it as "not a file inside this
  campaign's media dir". That meant an agent couldn't review or re-cut a moved take. A file is now
  accepted when it is inside this campaign's folder, or inside any campaign folder under the media
  root **and** named by an asset of this campaign (its own file or a side file). Anything outside
  the media root, a symlink that escapes it, and the old campaign's other files are still refused.
  The gallery, retention and the archive already checked against the media root, so they were
  unaffected. Already-moved assets work with no migration.

## 0.6.3

- **Gallery images have "Open in new tab", like images in chat.** It's the third hover button,
  after Download and View fullscreen, with the chat's icon and label. The gallery's previews are
  private to the view, so the button asks the agent for a **15-minute signed link** to that one
  file and opens it in a new browser tab. In the desktop app it opens in your system browser,
  the same as a chat image. It works through the fleet hub too
  (`/agents/<slug>/plugins/campaign/open/…`). If your browser blocks the pop-up, the card says so
  and shows the link to click.
  - New gated route `POST /api/plugins/campaign/assets/{id}/open-link` returns
    `{url, expires_in, exp}`. It answers 404 for a missing, pruned or out-of-folder file, and
    415 for anything that isn't an image or video.
  - New public route `GET /plugins/campaign/open/{id}?exp=…&sig=…` (added to `public_paths`)
    serves the file `inline` with `Cache-Control: private, no-store`, `nosniff`,
    `Referrer-Policy: no-referrer` and the gallery's sandbox CSP. It refuses with 403 any link
    that is expired, forged, made for another asset, or made before the file was re-rendered or
    moved, and any file outside the media folder.
  - The signature is an HMAC over the asset id, the expiry and the file (its path, size, mtime
    and inode). The key is a random per-instance secret in `<data_dir>/open-link.key` (mode 600),
    created atomically. Deleting that file revokes every outstanding link, with no restart.
  - The route opens the file once (never following a final symlink), checks that descriptor,
    and streams exactly those bytes. Swapping the file for a symlink mid-request can't serve
    anything else.

## 0.6.2

- **Gallery images open like images in chat.** A still, card or GIF in the gallery now has the
  same hover buttons as an image in chat, **Download** and **View fullscreen**, and opens in the
  same Lightbox (Escape, the backdrop or × closes it). Clicking the image itself opens it too.
  It uses the design system's own image and Lightbox styles, so it looks the same as chat. There's
  no "Open in new tab": the gallery's files are private to the view and can't be opened outside it.

## 0.6.1

- **The archive's operator routes are actually served.** `GET /api/plugins/campaign/archive`
  (status), `POST …/archive/backfill` and `POST …/archive/drain` were registered as a second router at
  the same prefix as the data routes. The host keeps one router per prefix, so since 0.5.0 it
  dropped them (logging "registered a second router … dropped") and they returned 404. The
  background backup pass was unaffected. They now mount at their own prefix with the same URLs. The
  test registry drops a duplicate prefix the way the host does, so this can't regress silently.

## 0.6.0

- **The protoContent archive can act as a GitHub App instead of a personal token.**
  New settings `archive_app_id` (0 = off), `archive_app_installation_id` (0 = discovered from
  `archive_repo`) and `archive_app_private_key_path`, and a new secret `archive_app_private_key`
  (the app's PEM — a one-line paste from Settings is re-wrapped, so dropped newlines don't
  matter). When an app id is set the app wins over `archive_token`. Each pass signs an RS256
  JWT and mints an installation token **scoped to the archive repo only** (Contents + Pull
  requests write), cached until 5 minutes before expiry and re-minted once on a 401. Commits and
  the catalog PR are authored by the app's bot. The key, JWT and minted token are redacted
  from every error, log line and status. `PyJWT[crypto]` (already shipped by protoAgent via
  `mcp`) is declared as an optional host dep.
- **`GET /archive` and `campaign_backup` show the active auth mode** — `app`, `token` or `none`.
- **Catalog PRs are safe to auto-merge.** An automated reviewer may merge a catalog PR as soon as
  protoContent's CI is green, so each PR opens only after its branch holds the whole catalog,
  and if a PR merges while a later commit is landing, the pass reopens a fresh PR with the full
  catalog instead of stranding the new entries on a merged branch.

## 0.5.1

- **The gallery shows which approved assets are backed up.** An approved asset whose file is on its
  campaign's protoContent release and listed in the catalog gets a **backed up** badge. Hovering
  shows the release and when it was uploaded. The asset API returns this as `archived` (`at`,
  `release_tag`); it's `null` until the catalog PR has the entry.

## 0.5.0

- **Retention — the gallery prunes its intermediates (report-only until you flip it).** A
  daily background pass applies the policy: superseded files go 7 days after they were
  superseded (the row stays as a tombstone, so the retake chain still reads); rendered and
  captured intermediates go after 7 days unless something kept depends on them; planned rows
  with no file drop after 30 days. **Approved and ready-for-review assets are never deleted**;
  ready-for-review ones idle 14+ days get a **stale** badge. Dependencies are a closure over the
  parent chain, montage inputs, bookended raw masters and a take's stills — when in doubt, it
  keeps. New setting `retention_mode` (`report` default · `prune` · `disabled`, operator-only),
  new tool `campaign_prune` (dry run by default), and operator routes `GET /retention` /
  `POST /retention/prune`.
- **Collections — gather the keepers, start fresh.** `campaign_collect` moves or copies assets
  into another campaign **with their lineage** (the takes and renders they were made from, a
  montage's inputs), dry run first. Move keeps ids, files and approvals; copy duplicates the
  files into the target's folder and re-points every id and path. `campaign_archive` hides a
  campaign from `campaign_list` and the gallery picker (**Show archived**) and restores its old
  status on the way back. The agent can't move an approved asset and its copy of one lands for
  review; the operator's `POST /campaigns/{id}/collect` and `/archive` routes do both.
  `GET /campaigns` now leaves archived campaigns out unless `include_archived=true`.
- **Approved media is backed up to protoContent.** A background pass finds every approved asset
  that isn't backed up yet (no hook needed — it reconciles each minute while enabled), uploads the file as a release asset (release `media/<campaign>`, never "latest",
  content-addressed so the same bytes upload once), records `meta.archive = {url, sha256, at}`,
  and batches the campaign's catalog (`specs/media/catalog/<slug>.json`) onto ONE open PR per
  campaign in protoContent — never merged by the plugin. Retries with backoff; idempotent by
  sha256 (catalog entries upsert by sha256); `campaign_backup(backfill=true)` / `POST /archive/backfill`
  queue every approved asset.
  New settings `archive_enabled`, `archive_repo`, `archive_catalog_dir`, and the secret
  `archive_token` (fine-grained PAT on protoContent only: Contents RW + Pull requests RW); all
  operator-only. Off by default.

## 0.4.3

- **Gallery timestamps — see when a clip was made** (#27). Each card shows a relative time
  ("12 min ago") with the absolute local date + time on hover: the file's make time is the
  shot/render folder stamp (`YYYYMMDD-HHMMSS`, UTC), falling back to the file's mtime; a render
  also names its source take's time, and a planned row's own creation time shows when it differs.
- **Sort control:** newest first (default), oldest first, or asset #.
- **The retake chain reads by time:** "Superseded by #42 · 3 min later" on the old take, and
  "Replaces #41 · 3 min earlier" on the new one.
- `GET /api/plugins/campaign/campaigns/{id}/assets` adds `created_at`, `updated_at`, `made_at`,
  `made_from` (`stamp` | `mtime` | ``) and `take_at` per asset (no schema change — the rows
  already carried `created`/`updated`).

## 0.4.2

- **protoLabs bookends v1 are the default everywhere.** The protoLabs brand kit carries them
  (`bookends:` in `brands/protolabs/brand-kit.yaml`, with the real splash bumper
  `protoagent-splash.mp4`): splash → 300 ms fade → title card → edge sweep → content → edge sweep →
  bumper → 300 ms fade → Star CTA. `campaign_produce_video` defaults to them; montages and
  storyboards add them (`output.bookends`: auto | true | false — false for loop tiles); every
  `campaign_render` mp4 gets them (`bookends: brand | none`). Operator intro/outro settings win.
- **Edge sweep only.** The Boot Seam transition is removed: `transition: boot_seam`
  is now a validation error that points at `edge_sweep`, `cut` or `fade`, and it is gone from
  `transitions.json` (profile 2.0.0).
- **Brand intro:** splash → title card is a short crossfade; title card → main clip is the edge
  sweep.
- **Brand outro:** main clip → bumper is the edge sweep; bumper → CTA card is the same short
  crossfade. The final-caption guard and its timing are unchanged.
- **The bumper fade:** `bumper_fade_ms` on the intro and outro presets (default 300; 0 = a cut) —
  a dissolve on the brand easing, frame-quantized like the sweep; reduced motion makes it a cut.
  (`into_cta` overrides the outro's with any style.)
- Montages still default to `edge_sweep` between beats.

## 0.4.1

- Preflight identifies its own console through core's `graph.sdk.console_url()` (#24).

## 0.4.0

- 2K device-pixel capture (`capture: device`), the brand intro/outro, `campaign_produce_video`,
  and the signature transitions (protoContent#606), frame-exact (#16, #17, #21, #23).

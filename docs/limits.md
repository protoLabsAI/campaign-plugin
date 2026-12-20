# Hard limits, not folklore

`limits.py` is the only table of platform constraints, and it holds only *documented* limits —
GitHub's 10 MB image/GIF and free-plan video attachment ceilings, its 100 MB paid-plan video
ceiling, the repository social preview (< 1 MB, ≥ 640×320, 1280×640 recommended), and for
montages: X post video (512 MB, 0.5–140 s without Premium), X API video (≤ 1280×1024),
LinkedIn feed video (5 GB, 3 s–15 min, 256×144–4096×2304) and YouTube Shorts (vertical or
square, ≤ 3 min). Rows can carry `max_duration_s` / `min_duration_s`, `max_width` /
`max_height` and `orientations` besides bytes and minimum dimensions. Every row
carries its `source` URL and `as_of` date; bytes are counted as decimal MB to be safe.
Override or add rows with the **Hard-limit overrides** setting. Soft norms (ideal clip length,
"best" aspect) are deliberately absent — the agent researches them and writes them into the
plan as sourced, dated assumptions.

## Deliverable quality

Every deliverable mp4 — `campaign_render`, the brand bookends around it, `campaign_produce_video`'s
review cut, and montages — is H.264 (libx264 `-preset slow`), yuv420p, `+faststart`, at
**crf 16**: the same quality as the `capture: device` master, so a 2K take's smallest text
stays crisp at 100 %. Pass `crf` to choose a smaller file on purpose; a `crf` above 20 comes back
with a warning that small text may soften.

**Colour: Rec.709, converted and tagged.** A browser screenshot is sRGB. Before #72 every encode
converted it with ffmpeg's default BT.601 matrix and left the stream untagged, and players and
platform transcoders that assume BT.709 for HD shifted the brand colours. Now the capture encode,
renders, bookends and montages all convert with the BT.709 matrix into limited range and then tag
the frames and the H.264 header (`master.py`). An older BT.601 take converts correctly when it's
re-rendered.

**The master check.** Every mp4 render and montage is checked from the file; the result is stored
on the asset as `meta.master` and shown as one line in the reply. A produced video's check is its
`master` self-review gate (kept with the other gates in the job and on the asset's `meta.gates`):

- progressive H.264, yuv420p, limited-range Rec.709 tags, square pixels;
- a constant frame cadence (every frame step is 1/fps);
- the colour codes in the first coded H.264 header and in the MP4 colour box both say limited
  Rec.709 (a file can report Rec.709 in ffprobe's merged view while one of them says
  "unspecified");
- with audio: AAC 48 kHz stereo that starts with the first picture.

A failed check doesn't fail a render; it's a `⚠ master:` line naming each problem. In
`campaign_produce_video` it's one of the self-review gates. The checks are ported from Cinetic
Studio's `review.py` (MIT).

**Frame rate.** A take shot at 60 fps (`capture: {scale: device, fps: 60}`) renders at 60 fps unless
the output names an `fps`, so pointer glides and scrolls stay smooth. Other takes render at 30. Under
a byte cap (`limit` / `max_bytes`) it renders at 30 with a warning, because the size ladder trades
CRF and width, not frame rate; `fps: 60` keeps 60 on purpose.

A byte ceiling never degrades a deliverable silently:

| Ceiling | What the mp4 does |
|---|---|
| none | one encode at the output's `crf` (16) |
| a platform `limit` that caps bytes (e.g. `github_attachment_video_free`) | steps CRF, then width (render) or a capped bitrate (montage), until it fits; any step past crf 20 or below full width comes back in `warnings` (`quality traded to fit …`); still over → a violation, not ready |
| a bare `max_bytes` (no platform limit) | steps CRF up to crf 20 at full width and stops; still over → kept at that quality with a `kept deliverable quality …` warning, not a violation |

`produce_video`'s GitHub variant is the one routinely size-limited output (10 MB). X's 512 MB
cap is no constraint at these lengths. GIFs keep their own fps/width ladder, and posters are PNG.

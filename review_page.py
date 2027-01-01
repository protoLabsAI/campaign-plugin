"""The gallery's review screen: watch a clip, pin notes to moments, send them back, check the answers (#80).

CSS and JavaScript that ``view.py`` puts into its page. It shares that page's ``api``, ``esc``, ``blobs``,
``loadAssets`` and small helpers. A saved note is a draft until the operator sends it; nothing here talks to
the agent.
"""

from __future__ import annotations

CSS = r"""
  .rv-line{align-self:flex-start;border:0;background:none;padding:2px 0;color:var(--pl-color-fg-muted,#999)}
  .rv-line.hot{color:var(--pl-color-accent-fg,#b8a6f5);font-weight:500}
  .prev.opens{cursor:pointer;position:relative}
  .prev.opens:focus-visible,.rv :focus-visible,.rv-line:focus-visible{outline:2px solid var(--pl-color-focus,#9b87f2);outline-offset:-2px}
  .prev .glyph{position:absolute;inset:0;margin:auto;width:44px;height:44px;border-radius:50%;display:grid;place-items:center;
    background:rgba(0,0,0,.6);color:white;pointer-events:none}
  .rv{position:fixed;inset:0;z-index:900;container:rv/inline-size;background:var(--pl-color-overlay,rgba(0,0,0,.6));font-size:14px}
  .rv *{box-sizing:border-box;min-width:0}
  .rv-scrim{height:100%;padding:20px;display:grid;place-items:center}
  .rv-dlg{position:relative;width:min(1400px,100%);height:100%;display:flex;flex-direction:column;overflow:hidden;
    background:var(--pl-color-bg-raised,#131316);border:1px solid var(--pl-color-border,#2a2a2a);border-radius:var(--pl-radius-lg,8px)}
  .rv button{min-height:36px;padding:6px 14px;font-size:13px;background:transparent;border-color:var(--pl-color-border-strong,#444);
    border-radius:var(--pl-radius,4px)}
  .rv button:disabled{opacity:.5;cursor:not-allowed}
  .rv button.main{background:var(--pl-color-fg,#eee);color:var(--pl-color-bg,#111)}
  .rv button.icon{width:40px;height:40px;padding:0;border:0;display:grid;place-items:center;font-size:20px;flex:none}
  .rv-hd,.rv-ft,.rv-tl{display:flex;align-items:center;gap:10px;padding:10px 16px;flex:none}
  .rv-hd{border-bottom:1px solid var(--pl-color-border,#2a2a2a)} .rv-hd>div{flex:1}
  .rv-hd b{font-weight:600;overflow-wrap:anywhere}
  .rv-ft{border-top:1px solid var(--pl-color-border,#2a2a2a);justify-content:flex-end}
  .rv-err{padding:8px 16px;color:var(--pl-color-status-error,#e5484d);flex:none}
  .rv .muted{color:var(--pl-color-fg-muted,#999);font-size:13px}
  .rv-bd{flex:1;min-height:0;display:grid;grid-template:minmax(0,1fr)/minmax(0,1fr) 340px}
  .rv-left{display:flex;flex-direction:column;min-height:0}
  .rv-stage{flex:1;min-height:0;container-type:size;display:grid;place-items:center;background:var(--pl-color-bg-inset,#060608)}
  .rv-media{position:relative;aspect-ratio:var(--ar);width:min(100cqw,calc(100cqh*var(--ar)));touch-action:manipulation}
  .rv-media.clip{cursor:pointer} .rv-media.placing{cursor:crosshair;outline:2px solid var(--pl-color-accent,#9b87f2);outline-offset:-2px}
  .rv-media video,.rv-media img{width:100%;height:100%;display:block;object-fit:contain;pointer-events:none;user-select:none}
  .rv-copy{padding:24px;white-space:pre-wrap;overflow:auto;max-height:100%}
  .rv-hint{position:absolute;inset:8px 8px auto;display:flex;justify-content:center;pointer-events:none;z-index:3}
  .rv-hint span{display:flex;align-items:center;gap:6px;pointer-events:auto;padding:3px 4px 3px 14px;border-radius:99px;font-size:13px;
    background:var(--pl-color-bg-raised,#131316);border:1px solid var(--pl-color-border-strong,#444)}
  .rv .rv-hint button{border:0;text-decoration:underline;padding:6px 10px}
  .rv-pin{position:absolute;width:26px;height:26px;margin:-13px;border-radius:50%;display:grid;place-items:center;touch-action:none;
    font-size:12px;font-weight:600;background:var(--pl-color-accent,#9b87f2);color:var(--pl-color-fg-on-accent,#111);
    border:2px solid white;box-shadow:0 1px 5px rgba(0,0,0,.5)}
  .rv-pin.draft{cursor:grab} .rv-pin.sm{width:18px;height:18px;margin:-9px;font-size:10px}
  .rv-time{font-variant-numeric:tabular-nums;white-space:nowrap}
  .rv-track{position:relative;flex:1;height:36px}
  .rv-track input{position:absolute;inset:0;width:100%;height:100%;margin:0;padding:0;border:0;background:none;
    accent-color:var(--pl-color-accent,#9b87f2);cursor:pointer}
  .rv .rv-mark{position:absolute;top:-3px;width:10px;height:10px;min-height:0;margin-left:-5px;padding:0;border:0;border-radius:50%;
    background:var(--pl-color-accent,#9b87f2);z-index:1}
  .rv-mark::after{content:"";position:absolute;inset:-9px -8px -2px} .rv .rv-mark.on{width:14px;height:14px;margin-left:-7px;top:-5px}
  .rv-side{border-left:1px solid var(--pl-color-border,#2a2a2a);overflow:auto;padding:14px;display:flex;flex-direction:column;gap:8px}
  .rv h3{margin:0;font-size:14px;font-weight:600} .rv p{margin:0}
  .rv button.rv-note{width:100%;text-align:left;display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:2px 10px;
    padding:9px 10px;border-color:transparent;font-size:14px;line-height:1.5;flex:none}
  .rv button.rv-note.on{background:var(--pl-color-bg-subtle,#1c1c22);border-color:var(--pl-color-border-strong,#444)}
  .rv-note p{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
  .rv-num{width:22px;height:22px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:600;
    background:var(--pl-color-accent,#9b87f2);color:var(--pl-color-fg-on-accent,#111)}
  .rv-num.none{background:var(--pl-color-bg-subtle,#1c1c22);color:var(--pl-color-fg-muted,#999)}
  .rv-box{display:flex;flex-direction:column;gap:10px;padding:12px;flex:none;background:var(--pl-color-bg-raised,#131316);
    border:1px solid var(--pl-color-border-strong,#444);border-radius:var(--pl-radius-lg,8px)}
  .rv-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap} .rv-row .grow{flex:1;text-align:center}
  .rv textarea{width:100%;min-height:84px;font-size:16px;padding:9px;resize:vertical;background:var(--pl-color-bg,#111)}
  .rv .rv-seg button{min-height:32px;border-color:transparent;padding:4px 12px} .rv-seg{align-self:flex-start}
  .rv .rv-seg [aria-pressed=true]{background:var(--pl-color-bg-subtle,#1c1c22);border-color:var(--pl-color-border-strong,#444)}
  .rv-text{white-space:pre-line;overflow-wrap:anywhere}
  .rv-pair{display:grid;grid-template-columns:1fr 1fr;gap:8px} .rv-pair figure{margin:0}
  .rv .rv-shot{position:relative;display:block;width:100%;padding:0;border:0;cursor:zoom-in;overflow:hidden}
  .rv-shot img{display:block;width:100%}
  .rv-over{position:absolute;inset:0;z-index:6;display:grid;place-items:center;padding:16px;background:var(--pl-color-overlay,rgba(0,0,0,.6))}
  .rv-over .rv-box{width:min(420px,100%);gap:14px} .rv-over .rv-row{justify-content:flex-end}
  .rv-list{width:min(640px,100%);height:auto;max-height:100%} .rv-list .rv-side{border:0}
  .rv-toast{position:fixed;left:50%;top:12px;transform:translateX(-50%);z-index:950;padding:10px 16px;border-radius:var(--pl-radius-md,6px);
    background:var(--pl-color-bg-raised,#131316);border:1px solid var(--pl-color-border-strong,#444);box-shadow:0 8px 28px rgba(0,0,0,.4)}
  .rv-toast:empty{display:none}
  @container rv (max-width:959px){
    .rv-scrim{padding:0} .rv-dlg{border:0;border-radius:0} .rv-list{height:100%}
    .rv-bd{grid-template:auto minmax(0,1fr)/minmax(0,1fr)}
    .rv-stage{container-type:inline-size} .rv-media{width:min(100cqw,calc(var(--vh)*var(--ar)))}
    .rv-side{border-left:0;border-top:1px solid var(--pl-color-border,#2a2a2a)} .rv-pair{grid-template-columns:1fr}
  }
  @container rv (max-width:480px){
    .rv button{min-height:44px} .rv button.icon{width:44px;height:44px} .rv-tl{padding:6px 10px;gap:6px} .rv-len{display:none}
    .rv-ft{flex-direction:column-reverse;align-items:stretch}
    .rv-editor{position:absolute;inset:auto 0 0;z-index:4;border-radius:12px 12px 0 0;padding:16px;box-shadow:0 -8px 28px rgba(0,0,0,.4)}
  }
"""

JS = r"""
  // ── The review screen ─────────────────────────────────────────────────────────────────────────
  // S: the open review. A note the operator saves is a draft on the server until they send it.
  let S = null, toastTimer = 0;
  const q = (sel, root = S && S.root) => root ? root.querySelector(sel) : null;
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const clock = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
  const share = (n) => Math.min(1, Math.max(0, n));
  const isVideoFile = (a) => /\.(webm|mp4|mov)$/i.test(a.path || "");
  const canOpen = (a) => !retired(a) && (a.has_file || a.can_review);
  const ICON_PLAY = '<svg width="18" height="18" viewBox="0 0 18 18" fill="currentColor" aria-hidden="true"><path d="M4 2l12 7-12 7z"/></svg>';
  const ICON_PAUSE = '<svg width="18" height="18" viewBox="0 0 18 18" fill="currentColor" aria-hidden="true"><path d="M4 2h4v14H4zM10 2h4v14h-4z"/></svg>';
  const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}) }).then(r => r.json());

  function toast(text){
    let t = document.querySelector(".rv-toast");
    if (!t) { t = document.createElement("div"); t.className = "rv-toast"; t.setAttribute("role", "status"); document.body.append(t); }
    t.textContent = text; clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.textContent = ""; }, 2600);
  }
  // The one line a card gets, only when there is something to know.
  function noteLine(a){
    const p = a.pinned || {};
    if (retired(a) || a.status === "approved" || !canOpen(a)) return "";
    const [text, hot] = p.draft ? [`${plural(p.draft, "note")} not sent yet`, ""] : p.answered ? [`${plural(p.answered, "answer")} to look at`, "hot"]
      : p.open ? [`${plural(p.open, "note")} sent`, ""] : ["", ""];
    return text && `<button class="rv-line ${hot}" data-act="review">${text}</button>`;
  }

  const answered = (n) => !!n.answer;
  const spotOf = (n) => n.asset_id === S.a.id ? { t: n.at_s, x: n.x, y: n.y } : { t: n.answer_at_s, x: null, y: null };
  const drafts = () => S.notes.filter(n => n.state === "draft" && (n.answer_asset_id || n.asset_id) === S.a.id);
  const waiting = () => S.notes.filter(n => n.state === "answered");
  function sortNotes(){
    S.notes.sort((a, b) => (spotOf(a).t ?? -1) - (spotOf(b).t ?? -1) || a.id - b.id);
    if (S.sel) S.sel = S.notes.find(n => n.id === S.sel.id) || null;
  }
  const keep = (n) => { const i = S.notes.findIndex(x => x.id === n.id); if (i < 0) S.notes.push(n); else S.notes[i] = n; sortNotes(); };

  async function openReview(a){
    if (S) return;
    const root = document.createElement("div");
    root.className = "rv"; root.addEventListener("click", onClick); root.addEventListener("input", onInput);
    root.addEventListener("pointerdown", onDrag);
    const clip = a.has_file && isVideoFile(a);
    const mine = S = { a, root, clip, dur: a.duration_s || 0, t: 0, notes: [], sel: null, placing: false, cursor: null, edit: null,
      reopen: null, busy: false, video: null, raf: 0, pictures: [] };
    const made = madeTs(a), ar = a.width && a.height ? a.width / a.height : 16 / 9;
    const meta = [clip && S.dur ? clock(S.dur) : "", Number.isNaN(made) ? "" : `made ${relTime(made)}`].filter(Boolean).join(" · ");
    root.innerHTML = `<div class="rv-scrim"><div class="rv-dlg" role="dialog" aria-modal="true" aria-label="Review ${esc(a.title || "untitled")}" tabindex="-1">` +
      `<div class="rv-hd"><div><b>${esc(a.title || "(untitled)")}</b><p class="muted">${esc(meta)}</p></div><button class="icon" data-do="close" aria-label="Close">×</button></div>` +
      `<div class="rv-err" role="alert" hidden></div>` +
      `<div class="rv-bd"><div class="rv-left"><div class="rv-stage" style="--ar:${ar};--vh:${ar < 1 ? 55 : 60}vh">` +
        (a.has_file ? `<div class="rv-media ${clip ? "clip" : ""}"><div class="muted">loading…</div><div class="rv-pins"></div><div class="rv-hint" hidden></div></div>`
          : `<div class="rv-copy muted">${a.kind === "copy_ref" ? "This copy is in the Social Studio queue." : "This file can't be opened. You can still send it back."}</div>`) +
      `</div><div class="rv-tl">` +
        (clip ? `<button class="icon" data-do="play" aria-label="Play">${ICON_PLAY}</button><span class="rv-time">0:00</span>` +
          `<div class="rv-track"><input type="range" min="0" max="${S.dur || 1}" step="any" value="0" aria-label="Position in clip"><div class="rv-marks"></div></div>` +
          `<span class="rv-len muted">${clock(S.dur)}</span>` : `<span style="flex:1"></span>`) +
        `<button data-do="add">Add note</button></div></div><div class="rv-side"></div></div><div class="rv-ft"></div></div></div>`;
    document.body.append(root);
    document.querySelector(".wrap").inert = true;
    document.addEventListener("keydown", onKey);
    draw();
    (q("[data-do=play]") || q("[data-do=add]")).focus();
    const fail = (e) => { if (S === mine) problem(`Couldn't open it: ${e.message}`); };
    const loaded = a.has_file ? media(a).then(url => {
      if (S !== mine) return;
      const el = document.createElement(clip ? "video" : "img");
      el.src = url;
      if (clip) {
        S.video = el; el.playsInline = true; el.preload = "auto";
        el.addEventListener("loadedmetadata", () => { if (!S || S !== mine) return;
          if (!S.dur && Number.isFinite(el.duration)) { S.dur = el.duration; q("input[type=range]").max = S.dur; q(".rv-len").textContent = clock(S.dur); }
          if (S.t) el.currentTime = S.t; paint(); marks(); });
        for (const ev of ["play", "pause", "ended", "seeked"]) el.addEventListener(ev, () => { if (S === mine) { playing(); paint(); } });
      } else el.alt = a.title || "";
      q(".rv-media > .muted").replaceWith(el);
    }) : Promise.resolve();
    loaded.catch(fail);
    try {
      const { notes } = await api(`/assets/${a.id}/notes`).then(r => r.json());
      if (S !== mine) return;
      S.notes = notes; sortNotes();
      const first = waiting()[0];
      if (first) select(first); else draw();
    } catch (e) { fail(e); }
  }
  async function media(a){
    let url = blobs.get(a.id);
    if (!url) { url = URL.createObjectURL(await api(`/file/${a.id}`).then(r => r.blob())); blobs.set(a.id, url); }
    return url;
  }
  function problem(text){ const e = q(".rv-err"); if (e) { e.hidden = !text; e.textContent = text || ""; } }

  function shut(){
    const id = S.a.id;
    cancelAnimationFrame(S.raf); if (S.video) S.video.pause();
    for (const u of S.pictures) URL.revokeObjectURL(u);
    S.root.remove(); S = null;
    document.removeEventListener("keydown", onKey);
    document.querySelector(".wrap").inert = false;
    loadAssets().catch(e => showErr(String(e))).then(() => {
      const card = document.querySelector(`.card[data-id="${id}"]`);
      (card?.querySelector("[data-act=review]") || document.getElementById("refresh")).focus(); });
  }
  const typed = () => S.edit && S.edit.text.trim() && S.edit.text.trim() !== (S.edit.note?.text || "") || S.reopen && S.reopen.trim();
  function close(){
    if (!typed()) return shut();
    const again = S.reopen !== null;
    ask("Keep this note?", "Keep it", async () => { if (await (again ? reopen() : save())) shut(); }, "Discard", shut);
  }
  function ask(text, yes, onYes, no, onNo){
    const back = document.activeElement, over = document.createElement("div");
    over.className = "rv-over";
    over.innerHTML = `<div class="rv-box" role="alertdialog" aria-modal="true" aria-label="${esc(text)}"><b>${esc(text)}</b><div class="rv-row"><button>${esc(no)}</button><button class="main">${esc(yes)}</button></div></div>`;
    const [b, a] = over.querySelectorAll("button");
    over.dismiss = () => { over.remove(); if (back?.isConnected) back.focus(); };
    b.onclick = () => { over.dismiss(); onNo(); }; a.onclick = () => { over.dismiss(); onYes(); };
    q(".rv-dlg").append(over); a.focus();
  }

  // ── drawing ──
  const STATE = { open: "Sent", answered: "Answered", accepted: "✓ Done" };
  const label = (n) => n.state !== "accepted" && n.state !== "answered" && answered(n) ? "Reopened"
    : n.state === "draft" ? (S.notes.some(answered) ? "New" : "") : STATE[n.state];
  const whenText = (n) => { const t = n.at_s; return t == null ? (S.clip ? "Whole clip" : "") : clock(t); };
  function answerBox(n, k){
    const figure = (which, text) => !n[which] ? "" : `<figure><figcaption class="muted">${text}</figcaption><button class="rv-shot" data-zoom="${which}" aria-label="${text}, larger">` +
      `<img data-frame="${n.id}/${which}" alt="${text}">${which === "before" && n.x != null ? `<span class="rv-pin sm" style="left:${n.x * 100}%;top:${n.y * 100}%">${k}</span>` : ""}</button></figure>`;
    return `<div class="rv-box"><div><span class="muted">Your note${n.at_s == null ? "" : ` at ${clock(n.at_s)}`}</span><p class="rv-text">${esc(n.text)}</p></div>` +
      (n.before && n.after ? `<div class="rv-pair">${figure("before", "Before")}${figure("after", "After")}</div>` : `<span class="muted">No frames for this one</span>`) +
      `<div><span class="muted">What was done:</span><p class="rv-text">${esc(n.answer)}</p></div>` +
      (S.reopen !== null ? `<textarea aria-label="What's still not right?" placeholder="What's still not right? (optional)" maxlength="1000">${esc(S.reopen)}</textarea>` +
          `<div class="rv-row"><button class="main" data-do="reopen-save">Reopen note</button><button data-do="reopen-cancel">Cancel</button></div>`
        : n.state === "open" ? "" : `<div class="rv-row">${n.state === "accepted" ? "" : `<button class="main" data-do="accept">Looks right</button>`}` +
          `${n.state === "draft" ? "" : `<button data-do="reopen">Reopen</button>`}</div>`) +
      `</div><div class="rv-row"><button data-do="prev" ${k < 2 ? "disabled" : ""}>Previous</button><span class="muted grow">Note ${k} of ${S.notes.length}</span>` +
      `<button data-do="next" ${k >= S.notes.length ? "disabled" : ""}>Next</button></div>`;
  }
  function side(){
    const e = S.edit, any = S.notes.some(answered);
    let h = "";
    if (e) h += `<div class="rv-box rv-editor"><b>${!S.clip ? (S.a.has_file ? "Note on the image" : "Note on the whole thing") : e.t == null ? "Note on the whole clip" : `Note at ${clock(e.t)}`}</b>` +
      (S.clip && e.x == null && !e.note ? `<div class="rv-seg" role="group" aria-label="What it is about"><button data-do="moment" aria-pressed="${e.t != null}">This moment</button><button data-do="whole" aria-pressed="${e.t == null}">Whole clip</button></div>` : "") +
      `<textarea aria-label="Note" placeholder="What should change here?" maxlength="1000">${esc(e.text)}</textarea>` +
      `<div class="rv-row"><button class="main" data-do="save" ${e.text.trim() ? "" : "disabled"}>Save note</button><button data-do="cancel">Cancel</button></div></div>`;
    h += `<h3>${any ? "Notes and answers" : "Notes"}</h3>`;
    if (!S.notes.length && !e) h += `<p class="muted">${S.clip ? "No notes yet. Pause on a moment and press Add note." : S.a.has_file ? "No notes yet. Press Add note and tap a spot." : "No notes yet."}</p>`;
    if (any && !waiting().length && !drafts().length && !S.notes.some(n => n.state === "open")) h += `<p class="muted">All notes look right.</p>`;
    S.notes.forEach((n, i) => {
      const on = S.sel === n, l = label(n);
      h += `<button class="rv-note ${on ? "on" : ""}" data-note="${n.id}" ${on ? 'aria-current="true"' : ""} aria-label="${esc(`Note ${i + 1}, ${n.at_s == null ? "whole" : "at " + clock(n.at_s)}: ${n.text}`)}">` +
        `<span class="rv-num ${n.x == null ? "none" : ""}">${i + 1}</span><p>${esc(n.text)}</p><span class="muted">${whenText(n)}</span>${l ? `<span></span><span class="muted">${l}</span>` : ""}</button>`;
      if (!on || e) return;
      if (answered(n)) h += answerBox(n, i + 1);
      else if (n.state === "draft") h += `<div class="rv-row" style="padding-left:42px"><button data-do="edit">Edit</button><button data-do="delete">Delete</button></div>`;
    });
    return h;
  }
  function draw(){
    const box = q(".rv-side"), top = box.scrollTop, n = drafts().length, off = S.edit || S.reopen !== null || S.placing || S.busy ? "disabled" : "";
    box.innerHTML = side(); box.scrollTop = top;
    const ok = S.a.can_review && S.a.status !== "approved";
    q(".rv-ft").innerHTML = (ok ? `<button class="${n || waiting().length ? "" : "main"}" data-do="approve" ${off}>Approve</button>` : "") +
      (n ? `<button class="main" data-do="send" ${off}>Send ${plural(n, "note")} back</button>` : "") +
      (!ok && !n ? `<span class="muted">${S.a.status === "approved" ? "Approved" : "Add a note to send it back."}</span>` : "");
    q("[data-do=add]").disabled = !!(S.edit || S.placing || S.reopen !== null);
    const hint = q(".rv-hint");
    if (hint) { hint.hidden = !S.placing; hint.innerHTML = S.placing ? `<span>Tap the spot this note is about.<button data-do="nospot">No spot</button></span>` : ""; q(".rv-media").classList.toggle("placing", S.placing); }
    marks(); paint(); frames();
    q("textarea")?.focus();
  }
  function marks(){
    const el = q(".rv-marks"); if (!el) return;
    el.innerHTML = !S.dur ? "" : S.notes.map(n => { const t = spotOf(n).t; return t == null ? "" :
      `<button class="rv-mark ${S.sel === n ? "on" : ""}" tabindex="-1" aria-hidden="true" data-note="${n.id}" style="left:calc(8px + (100% - 16px)*${share(t / S.dur)})"></button>`; }).join("");
  }
  // What follows the clip's position: the time, the scrub bar, and the pins of this half second.
  function paint(){
    if (S.clip) { q("input[type=range]").value = S.t; q(".rv-time").textContent = clock(S.t); }
    const el = q(".rv-pins"); if (!el) return;
    const pin = (x, y, text, cls = "") => `<span class="rv-pin ${cls}" style="left:${x * 100}%;top:${y * 100}%">${text}</span>`;
    let h = "";
    if (!S.video || S.video.paused) S.notes.forEach((n, i) => { const p = spotOf(n);
      if (p.x != null && S.edit?.note !== n && (p.t == null || Math.abs(p.t - S.t) < 0.5)) h += pin(p.x, p.y, i + 1); });
    if (S.edit && S.edit.x != null) h += pin(S.edit.x, S.edit.y, "+", S.edit.note ? "" : "draft");
    if (S.placing && S.cursor) h += pin(S.cursor.x, S.cursor.y, "+");
    el.innerHTML = h;
  }
  function frames(){
    for (const img of S.root.querySelectorAll("img[data-frame]")) {
      const [id, which] = img.dataset.frame.split("/"), mine = S;
      api(`/notes/${id}/frame/${which}`).then(r => r.blob()).then(b => { const u = URL.createObjectURL(b);
        if (S === mine) { S.pictures.push(u); img.src = u; } else URL.revokeObjectURL(u); }, () => { img.alt = "No picture"; });
    }
  }

  // ── playing ──
  function playing(){
    const on = S.video && !S.video.paused, b = q("[data-do=play]");
    b.innerHTML = on ? ICON_PAUSE : ICON_PLAY; b.setAttribute("aria-label", on ? "Pause" : "Play");
    cancelAnimationFrame(S.raf);
    if (on) { const step = () => { if (!S || S.video.paused) return; S.t = S.video.currentTime; paint(); S.raf = requestAnimationFrame(step); }; step(); }
  }
  const pause = () => { if (S.video && !S.video.paused) { S.video.pause(); S.t = Math.min(S.video.currentTime, S.dur || Infinity); } };
  function toggle(){ if (!S.video) return; if (S.video.paused) S.video.play().catch(e => problem(`Couldn't play it: ${e.message}`)); else pause(); }
  function seek(t){ pause(); S.t = Math.min(S.dur, Math.max(0, t)); if (S.video) S.video.currentTime = S.t; paint(); }
  function select(n){ S.sel = n; S.reopen = null; const t = spotOf(n).t; if (S.clip && t != null) seek(t); draw(); }
  function step(k){ const i = S.notes.indexOf(S.sel) + k; if (S.notes[i]) { select(S.notes[i]); q(".rv-note.on").scrollIntoView({ block: "nearest" }); } }

  // ── notes ──
  function add(){
    if (S.edit || S.placing || S.reopen !== null || S.busy) return;
    pause(); S.sel = null; S.cursor = null;
    if (!S.a.has_file) return place(null, null);
    S.placing = true; draw(); q("[data-do=nospot]").focus();
  }
  function place(x, y){ S.placing = false; S.edit = { t: S.clip ? S.t : null, x, y, text: "" }; S.cursor = null; draw(); }
  const home = () => (q("[data-do=play]") || q("[data-do=add]")).focus();
  // One request at a time: a second press while one runs does nothing. Resolves true when it worked.
  async function run(what, work){
    if (S.busy) return false;
    const mine = S; S.busy = true; problem("");
    try { await work(); return S === mine; }
    catch (e) { if (S === mine) problem(`${what} (${e.message})`); else showErr(`${what} (${e.message})`); return false; }
    finally { mine.busy = false; }
  }
  async function save(){
    const e = S.edit, mine = S; if (!e || !e.text.trim()) return false;
    const ok = await run("Couldn't save the note. It's still here. Try again.", async () => {
      const body = e.note ? { action: "edit", text: e.text } : { text: e.text, at_s: e.t, x: e.x, y: e.y };
      const { note } = await post(e.note ? `/notes/${e.note.id}` : `/assets/${mine.a.id}/notes`, body);
      if (S !== mine) return;
      keep(note); S.edit = null; S.sel = S.notes.find(n => n.id === note.id); });
    if (ok) { draw(); home(); toast("Note saved."); }
    return ok;
  }
  async function change(body, done){
    const n = S.sel, mine = S;
    const ok = await run("Couldn't change the note. Try again.", async () => { const { note } = await post(`/notes/${n.id}`, body); if (S === mine) { keep(note); S.reopen = null; } });
    if (ok) { toast(done); const next = waiting()[0]; if (next) select(next); else draw(); if (!q("textarea")) (q("[data-do=accept]") || home()) ?.focus?.(); }
    return ok;
  }
  const reopen = () => change({ action: "reopen", text: S.reopen || "" }, "Note reopened.");
  async function remove(){
    const n = S.sel, mine = S;
    if (await run("Couldn't delete the note. Try again.", async () => { await api(`/notes/${n.id}`, { method: "DELETE" }); if (S === mine) { S.notes = S.notes.filter(x => x !== n); S.sel = null; } })) { draw(); home(); toast("Note deleted."); }
  }
  async function send(){
    const id = S.a.id; let sent = 0;
    if (await run("Couldn't send the notes. They're still here. Try again.", async () => { ({ sent } = await post(`/assets/${id}/notes/send`)); })) { toast(`${plural(sent, "note")} sent to the agent.`); shut(); }
  }
  function approve(){
    const n = drafts().length, go = async () => { const id = S.a.id;
      if (await run("Couldn't approve it.", () => post(`/assets/${id}/review`, { decision: "approve" }))) { toast("Approved."); shut(); } };
    if (n) ask(`Approve without sending your ${n === 1 ? "note" : n + " notes"}?`, "Keep reviewing", () => {}, "Approve anyway", go); else go();
  }
  function zoom(btn){
    const over = document.createElement("div"); over.className = "rv-over";
    over.innerHTML = `<button class="rv-shot" style="width:auto;max-width:100%;cursor:zoom-out" aria-label="Close"></button>`;
    over.firstChild.append(...[...btn.childNodes].map(c => c.cloneNode(true)));
    over.dismiss = () => { over.remove(); btn.focus(); };
    over.onclick = (e) => { e.stopPropagation(); over.dismiss(); };
    q(".rv-dlg").append(over); over.firstChild.focus();
  }

  const DO = {
    close, play: toggle, add, nospot: () => place(null, null), save, send, approve, delete: remove,
    cancel: () => { S.edit = null; draw(); home(); }, moment: () => { S.edit.t = S.t; draw(); }, whole: () => { S.edit.t = null; draw(); },
    edit: () => { const n = S.sel; S.edit = { t: n.at_s, x: n.x, y: n.y, text: n.text, note: n }; draw(); },
    accept: () => change({ action: "accept" }, "Marked as done."),
    reopen: () => { S.reopen = ""; draw(); }, "reopen-save": reopen, "reopen-cancel": () => { S.reopen = null; draw(); q("[data-do=reopen]").focus(); },
    prev: () => step(-1), next: () => step(1),
  };
  function onClick(ev){
    const b = ev.target.closest("button");
    if (b) {
      if (b.disabled) return;
      if (b.dataset.do) return void DO[b.dataset.do]();
      if (b.dataset.zoom) return zoom(b);
      if (b.dataset.note && !S.edit && !S.placing && S.reopen === null) { const id = Number(b.dataset.note); select(S.notes.find(n => n.id === id)); q(".rv-note.on")?.focus(); }
      return;
    }
    const m = ev.target.closest(".rv-media");
    if (!m || S.edit) return;
    if (!S.placing) return toggle();
    const r = m.getBoundingClientRect();
    place(share((ev.clientX - r.left) / r.width), share((ev.clientY - r.top) / r.height));
  }
  function onInput(ev){
    if (ev.target.type === "range") return seek(Number(ev.target.value));
    if (S.edit) { S.edit.text = ev.target.value; q("[data-do=save]").disabled = !S.edit.text.trim(); } else S.reopen = ev.target.value;
  }
  function onDrag(ev){
    if (!ev.target.classList.contains("draft") || !S.edit) return;
    ev.preventDefault();
    const r = q(".rv-media").getBoundingClientRect(), edit = S.edit;
    const move = (e) => { edit.x = share((e.clientX - r.left) / r.width); edit.y = share((e.clientY - r.top) / r.height); if (S && S.edit === edit) paint(); };
    const up = () => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); removeEventListener("pointercancel", up); };
    addEventListener("pointermove", move); addEventListener("pointerup", up); addEventListener("pointercancel", up);
  }
  function onKey(ev){
    const k = ev.key, over = q(".rv-over"), inText = ev.target.tagName === "TEXTAREA", stop = () => ev.preventDefault();
    if (k === "Tab") {
      const all = [...(over || q(".rv-dlg")).querySelectorAll('button:not(:disabled):not([tabindex="-1"]),input,textarea')].filter(e => e.offsetParent);
      const i = all.indexOf(document.activeElement);
      if (ev.shiftKey ? i <= 0 : i < 0 || i === all.length - 1) { stop(); all.at(ev.shiftKey ? -1 : 0)?.focus(); }
      return;
    }
    if (over) { if (k === "Escape") { stop(); over.dismiss(); } return; }
    if (k === "Escape") {
      stop();
      if (S.placing) return place(null, null);
      if (S.reopen !== null) return typed() ? ask("Keep this note?", "Keep it", reopen, "Discard", DO["reopen-cancel"]) : DO["reopen-cancel"]();
      if (S.edit) return typed() ? ask("Keep this note?", "Keep it", save, "Discard", DO.cancel) : DO.cancel();
      return close();
    }
    if (inText) { if (k === "Enter" && (ev.metaKey || ev.ctrlKey)) { stop(); if (S.edit) save(); else reopen(); } return; }
    if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
    const arrow = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[k];
    if (S.placing) {
      if (arrow) { stop(); const c = S.cursor; S.cursor = c ? { x: share(c.x + arrow[0] * 0.05), y: share(c.y + arrow[1] * 0.05) } : { x: 0.5, y: 0.5 }; paint(); }
      else if (k === "Enter" && S.cursor) { stop(); place(S.cursor.x, S.cursor.y); }
      return;
    }
    if (S.edit || S.reopen !== null) return;
    if (k === "n" || k === "N") { stop(); add(); }
    else if (k === "[" || k === "]") step(k === "[" ? -1 : 1);
    else if (!S.clip) return;
    else if (k === "k" || (k === " " && ev.target.tagName !== "BUTTON")) { stop(); toggle(); }
    else if (arrow && arrow[0]) { stop(); seek(S.t + arrow[0] * (ev.shiftKey ? 5 : 1)); }
    else if (k === "," || k === ".") seek(S.t + (k === "," ? -1 : 1) / 30);
  }

  // ── Earlier notes: what the agent is shown from past assets, and the switch for each ──
  async function openEarlier(){
    const back = document.activeElement, root = document.createElement("div");
    let notes;
    try { ({ notes } = await api("/earlier-notes").then(r => r.json())); } catch (e) { showErr("Could not load earlier notes: " + e.message); return; }
    root.className = "rv";
    const rows = () => notes.map(n => `<div class="rv-box"><div><p class="rv-text">${esc(n.said)}</p><p class="muted rv-text">${esc(n.did)}</p></div><div class="rv-row"><span class="muted">${[n.times > 1 ? `said ${n.times} times` : "", n.off ? "off" : ""].filter(Boolean).join(" · ")}</span>` +
      `<button style="margin-left:auto" data-key="${esc(n.key)}">${n.off ? "Turn on" : "Turn off"}</button></div></div>`).join("");
    root.innerHTML = `<div class="rv-scrim"><div class="rv-dlg rv-list" role="dialog" aria-modal="true" aria-label="Earlier notes"><div class="rv-hd"><div><b>Earlier notes</b><p class="muted">The agent is shown the ones that fit when it plans something new.</p></div><button class="icon" aria-label="Close">×</button></div><div class="rv-err" role="alert" hidden></div><div class="rv-side"></div></div></div>`;
    const list = root.querySelector(".rv-side"), fill = () => { list.innerHTML = rows() || `<p class="muted">None yet. They come from notes the agent has answered.</p>`; };
    const end = () => { root.remove(); document.removeEventListener("keydown", key); document.querySelector(".wrap").inert = false; back?.focus(); };
    const key = (ev) => { if (ev.key === "Escape") { ev.preventDefault(); end(); } };
    root.querySelector(".icon").onclick = end; document.addEventListener("keydown", key);
    list.onclick = async (ev) => { const b = ev.target.closest("[data-key]"); if (!b) return; b.disabled = true;
      const i = notes.findIndex(n => n.key === b.dataset.key), err = root.querySelector(".rv-err");
      try { ({ note: notes[i] } = await post(`/earlier-notes/${b.dataset.key}`, { off: !notes[i].off })); err.hidden = true; fill(); list.querySelector(`[data-key="${notes[i].key}"]`)?.focus(); }
      catch (e) { err.hidden = false; err.textContent = `Couldn't change it: ${e.message}`; b.disabled = false; } };
    fill(); document.body.append(root); document.querySelector(".wrap").inert = true; root.querySelector(".icon").focus();
  }
  document.getElementById("earlier").addEventListener("click", openEarlier);
"""

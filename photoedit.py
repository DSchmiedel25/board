"""
photoedit.py — crop a photo to the Pixoo's 64x64 in the browser.

Used by the owner's page (control.py) and the guests' (guest.py). The page
posts the finished picture, so the Pi never handles a 12-megapixel JPEG and
whoever sends it sees the exact dots first. Call photoEditor({add, done}).
"""

CSS = r"""
/* Photo editor */
.edhead{display:flex;gap:10px;align-items:baseline;margin:14px 0 8px;
        font-family:inherit;font-size:12px;
        color:var(--slate);}
#edname{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.edstage{position:relative;width:300px;max-width:100%;margin:0 auto;
         aspect-ratio:1;background:#000;border-radius:12px;overflow:hidden;
         touch-action:none}      /* drag must not scroll the page */
#edcanvas{width:100%;height:100%;display:block;cursor:grab}
.edframe{position:absolute;inset:0;pointer-events:none;border-radius:12px;
  box-shadow:inset 0 0 0 2px rgba(255,255,255,.5)}
.edframe::before,.edframe::after{content:"";position:absolute;inset:0;
  border:1px dashed rgba(255,255,255,.22)}
.edframe::before{border-width:0 1px;left:33.33%;right:33.33%}
.edframe::after{border-width:1px 0;top:33.33%;bottom:33.33%}
.edmodes{display:flex;gap:8px;margin:12px 0 8px}
.mode{flex:1;margin:0;padding:11px;background:var(--sunk);color:var(--slate);
      font-size:15px}
.mode.on{background:var(--sodium);color:#12100c}
#edzoom,#edstart{width:100%;accent-color:var(--sodium)}
.edvideo{position:absolute;left:0;top:0;width:2px;height:2px;opacity:.01;pointer-events:none}
.edprev{display:flex;align-items:center;gap:12px;margin:12px 0}
#edout{width:64px;height:64px;image-rendering:pixelated;border-radius:8px;
       background:var(--sunk)}
#pick{position:absolute;opacity:0;width:0;height:0}
.filebtn{display:block;text-align:center;padding:15px;border-radius:13px;
  background:var(--sunk);color:var(--dust);font-size:19px;font-weight:700;
  cursor:pointer}
.pair{display:flex;gap:10px}.pair button{margin-top:0}
.ghost{background:var(--sunk);color:var(--dust)}
.sub{color:var(--slate);font-size:15px}
"""

HTML = r"""
  <div id="editor" hidden>
    <div class="edhead"><span id="edcount"></span><span id="edname"></span></div>
    <div class="edstage">
      <canvas id="edcanvas" width="300" height="300"></canvas>
      <div class="edframe"></div>
    </div>
    <div class="edmodes">
      <button type="button" class="mode on" data-mode="fill">Crop to fill</button>
      <button type="button" class="mode" data-mode="fit">Whole photo</button>
    </div>
    <div id="edtrim" hidden><div class="edhead"><span id="edwhen"></span></div>
      <input type="range" id="edstart" aria-label="Where the clip starts" min="0" max="1" step="0.1" value="0"></div>
    <div class="edhead"><span>Zoom</span></div>
    <input type="range" id="edzoom" aria-label="Zoom" min="100" max="400" value="100">
    <div class="edprev">
      <canvas id="edout" width="64" height="64"></canvas>
      <span class="sub">Board preview</span>
    </div>
    <div class="pair">
      <button type="button" class="ghost" id="edskip">Skip</button>
      <button type="button" id="edadd">Add to board</button>
    </div>
  </div>"""

JS = r"""
function photoEditor(on){
  const pick = document.getElementById("pick");
  const box = document.getElementById("editor");
  if (!pick || !box) return;

  const stage = document.getElementById("edcanvas");
  const cx = stage.getContext("2d");
  const out = document.getElementById("edout");
  const ox = out.getContext("2d", {willReadFrequently: true});
  const zoom = document.getElementById("edzoom");
  const say = document.getElementById("upstat"), add = document.getElementById("edadd");

  const trim = document.getElementById("edtrim"), start = document.getElementById("edstart"), when = document.getElementById("edwhen");
  const FPS = 8, MOST = 60, LONG = MOST / FPS;     // what the Pixoo can hold
  let film = null, long = 0, busy = false;         // the video being cut, if it is one

  let queue = [], img = null, mode = "fill", current = null;
  let scale = 1, base = 1, tx = 0, ty = 0;

  function reset(){
    const S = stage.width;
    base = (mode === "fill")
      ? Math.max(S / img.width, S / img.height)     // cover the square
      : Math.min(S / img.width, S / img.height);    // whole photo inside it
    scale = base;
    zoom.value = 100;
    tx = (S - img.width * scale) / 2;
    ty = (S - img.height * scale) / 2;
    draw();
  }

  function clamp(){
    if (mode !== "fill") return;                   // fit mode may sit centred
    const S = stage.width, w = img.width * scale, h = img.height * scale;
    tx = Math.min(0, Math.max(tx, S - w));
    ty = Math.min(0, Math.max(ty, S - h));
  }

  function paint(ctx, size){
    const k = size / stage.width;
    ctx.clearRect(0, 0, size, size);
    ctx.imageSmoothingQuality = "high";
    if (mode === "fit"){
      // blurred copy behind, so the gaps carry the photo's colour rather
      // than black bars — same treatment the posters get
      const cover = Math.max(size / img.width, size / img.height);
      ctx.save();
      ctx.filter = "blur(" + Math.max(2, size / 14) + "px) brightness(.55)";
      ctx.drawImage(img, (size - img.width * cover) / 2,
                    (size - img.height * cover) / 2,
                    img.width * cover, img.height * cover);
      ctx.restore();
    }
    ctx.drawImage(img, tx * k, ty * k, img.width * scale * k,
                  img.height * scale * k);
  }

  // --- a video. Everything happens here, on the phone: only the finished dots are sent.
  const after = (el, what, ms) => new Promise((ok, no) => {
    const t = setTimeout(() => no(new Error("slow")), ms);
    el.addEventListener(what, () => { clearTimeout(t); ok(); }, {once: true}); });
  const clock = s => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
  const span = () => Math.min(LONG, long);
  function drop(){ if (film){ film.pause(); URL.revokeObjectURL(film.src); film.removeAttribute("src"); film.load(); film.remove(); } film = null; trim.hidden = true; }
  function label(){ when.textContent = "Starts at " + clock(+start.value) + " and plays " + (span() < LONG ? Math.max(1, Math.round(span())) : "7.5") + " seconds"; }

  async function open(file){
    const v = document.createElement("video"); film = v;
    v.muted = v.playsInline = true; v.preload = "auto"; v.className = "edvideo";
    v.setAttribute("muted", ""); v.setAttribute("playsinline", "");
    document.body.append(v);
    try {
      const ready = after(v, "loadeddata", 20000), bad = new Promise((ok, no) => v.addEventListener("error", () => no(new Error("kind")), {once: true}));
      v.addEventListener("loadedmetadata", () => { v.currentTime = .001; v.play().catch(() => {}); }, {once: true});   // iPhones load no picture until asked
      v.src = URL.createObjectURL(file); v.load();
      await Promise.race([ready, bad]);
      if (!isFinite(v.duration)){ const known = after(v, "seeked", 8000); v.currentTime = 1e7; await known; v.currentTime = 0; }
      if (film !== v) return;
      long = isFinite(v.duration) ? v.duration : v.currentTime;
      if (!v.videoWidth || !(long >= 2 / FPS)) throw new Error("kind");
    } catch (e) {
      if (film !== v) return;
      drop(); say.className = "err"; say.textContent = "This phone can't open that video. Try another, or send a photo."; return next(); }
    v.width = v.videoWidth; v.height = v.videoHeight; img = v;
    start.max = Math.max(0, long - span()); start.value = 0; trim.hidden = false; start.hidden = long <= LONG; label();
    box.hidden = false; reset(); box.scrollIntoView({block: "nearest"}); play(); }

  // Plays the part that will be sent, over and over, in the crop and at its real size.
  function play(){ const v = film; if (!v) return;
    v.currentTime = +start.value; v.play().catch(() => {});
    const step = () => { if (film !== v || busy) return;
      if (v.currentTime >= +start.value + span() - .03 || v.ended){ v.currentTime = +start.value; v.play().catch(() => {}); }
      draw(); requestAnimationFrame(step); };
    requestAnimationFrame(step); }
  start.addEventListener("input", () => { label(); if (film) film.currentTime = +start.value; });

  async function cut(){ const v = film, n = Math.min(MOST, Math.max(2, Math.floor(span() * FPS))), dots = new Uint8Array(n * 64 * 64 * 3);
    v.pause();
    for (let i = 0; i < n; i++){
      say.className = ""; say.textContent = "Getting it ready, " + Math.round(i / n * 100) + "%";
      const at = Math.min(+start.value + i / FPS, Math.max(0, long - .02));
      if (Math.abs(v.currentTime - at) > .001){                       // some phones say they're there before the picture is
        const drawn = v.requestVideoFrameCallback ? new Promise(ok => { v.requestVideoFrameCallback(ok); setTimeout(ok, 200); }) : null;
        const there = after(v, "seeked", 8000); v.currentTime = at; await there; if (drawn) await drawn; }
      paint(ox, 64); const p = ox.getImageData(0, 0, 64, 64).data;
      for (let a = 0, b = i * 64 * 64 * 3; a < p.length; a += 4){ dots[b++] = p[a]; dots[b++] = p[a + 1]; dots[b++] = p[a + 2]; } }
    say.textContent = "Sending"; return new Blob([dots]); }

  function draw(){ clamp(); paint(cx, stage.width); paint(ox, 64); }

  function load(file){
    document.getElementById("edname").textContent = file.name;
    document.getElementById("edcount").textContent =
      queue.length ? (queue.length + 1) + " left" : "";
    say.textContent = say.className = "";
    drop();
    if (on.clips && (/^video\//.test(file.type) || /\.(mp4|mov|m4v|webm)$/i.test(file.name))){ say.textContent = "Opening";
      return open(file).then(() => { if (film) say.textContent = ""; }); }
    img = new Image();
    const url = URL.createObjectURL(file), mine = img;
    img.onload = () => { if (mine === img){ box.hidden = false; reset(); box.scrollIntoView({block: "nearest"}); }
      URL.revokeObjectURL(url); };
    img.onerror = () => { URL.revokeObjectURL(url); say.textContent = "That file won't open as a photo."; next(); };
    img.src = url;
  }

  function next(){
    if (!queue.length){ drop(); box.hidden = true; img = null; current = null; return; }
    current = queue.shift();
    load(current);
  }

  pick.addEventListener("change", async () => {
    const all = Array.from(pick.files || []);
    pick.value = "";                               // so the same one can be picked again
    queue = on.first ? await on.first(all) : all;
    if (!queue.length) return;
    const plain = document.querySelector(".plainup");
    if (plain) plain.hidden = true;
    next();
  });

  zoom.addEventListener("input", () => {
    const S = stage.width, cxp = S / 2, cyp = S / 2;
    const old = scale;
    scale = base * (zoom.value / 100);
    // zoom about the middle of the frame, not the top-left corner
    tx = cxp - (cxp - tx) * (scale / old);
    ty = cyp - (cyp - ty) * (scale / old);
    draw();
  });

  document.querySelectorAll(".mode").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mode").forEach(b => b.classList.remove("on"));
      btn.classList.add("on");
      mode = btn.dataset.mode;
      if (img && !busy) reset();
    });
  });

  let dragging = false, lx = 0, ly = 0;
  stage.addEventListener("pointerdown", e => {
    dragging = true; lx = e.clientX; ly = e.clientY;
    stage.setPointerCapture(e.pointerId);
  });
  stage.addEventListener("pointermove", e => {
    if (!dragging || !img || busy) return;
    const k = stage.width / stage.getBoundingClientRect().width;
    tx += (e.clientX - lx) * k; ty += (e.clientY - ly) * k;
    lx = e.clientX; ly = e.clientY;
    draw();
  });
  stage.addEventListener("pointerup", () => { dragging = false; });

  document.getElementById("edskip").addEventListener("click", () => { if (!busy) next(); });

  add.addEventListener("click", async () => {
    if (!current || add.disabled) return;
    add.disabled = busy = start.disabled = zoom.disabled = true;
    let ok = false, clip = null;
    try { clip = film && await cut(); }
    catch (e) { say.className = "err"; say.textContent = "That video wouldn't play through. Try another part, or another video."; }
    try { if (!film || clip) ok = await on.add(out, current, clip); } catch (e) { say.className = "err"; say.textContent = "Can't reach the board. Try again."; }
    add.disabled = busy = start.disabled = zoom.disabled = false;
    if (!ok && film) play();
    if (!ok) return;                               // still there to try again
    const last = !queue.length;
    next();
    if (last && on.done) on.done();
  });
}
"""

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
#edzoom{width:100%;accent-color:var(--sodium)}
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
  const ox = out.getContext("2d");
  const zoom = document.getElementById("edzoom");
  const say = document.getElementById("upstat"), add = document.getElementById("edadd");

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

  function draw(){ clamp(); paint(cx, stage.width); paint(ox, 64); }

  function load(file){
    document.getElementById("edname").textContent = file.name;
    document.getElementById("edcount").textContent =
      queue.length ? (queue.length + 1) + " left" : "";
    say.textContent = "";
    img = new Image();
    const url = URL.createObjectURL(file), mine = img;
    img.onload = () => { if (mine === img){ box.hidden = false; reset(); box.scrollIntoView({block: "nearest"}); }
      URL.revokeObjectURL(url); };
    img.onerror = () => { URL.revokeObjectURL(url); say.textContent = "That file won't open as a photo."; next(); };
    img.src = url;
  }

  function next(){
    if (!queue.length){ box.hidden = true; img = null; current = null; return; }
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
      if (img) reset();
    });
  });

  let dragging = false, lx = 0, ly = 0;
  stage.addEventListener("pointerdown", e => {
    dragging = true; lx = e.clientX; ly = e.clientY;
    stage.setPointerCapture(e.pointerId);
  });
  stage.addEventListener("pointermove", e => {
    if (!dragging || !img) return;
    const k = stage.width / stage.getBoundingClientRect().width;
    tx += (e.clientX - lx) * k; ty += (e.clientY - ly) * k;
    lx = e.clientX; ly = e.clientY;
    draw();
  });
  stage.addEventListener("pointerup", () => { dragging = false; });

  document.getElementById("edskip").addEventListener("click", next);

  add.addEventListener("click", async () => {
    if (!current || add.disabled) return;
    add.disabled = true;
    let ok = false;
    try { ok = await on.add(out, current); } catch (e) { say.textContent = "Can't reach the board. Try again."; }
    add.disabled = false;
    if (!ok) return;                               // still there to try again
    const last = !queue.length;
    next();
    if (last && on.done) on.done();
  });
}
"""

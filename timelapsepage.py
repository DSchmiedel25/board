#!/usr/bin/env python3
"""timelapsepage.py: the camera's page on the panel, at /timelapse."""
import json
import os
import re
import time

import timelapse


def state():
    s = timelapse.status()
    return json.dumps({"set_up": bool(s), **s, "settings": timelapse.settings(), "days": timelapse.days() if s else [], "long": timelapse.long() if s else {}})


def act(form):
    """Do what a button asked. Returns what went wrong, or ''."""
    root, do = timelapse.ROOT, form.get("do")
    was = timelapse.status()
    if not was:
        return "No camera is set up."
    if do == "save":
        return timelapse.change(form)
    if do == "video":
        day = form.get("day", "")
        if day not in timelapse.LONG and not timelapse.DAY.fullmatch(day) or \
                not (timelapse.picked(day) if day in timelapse.LONG else timelapse.photos(day)):
            return "There are no photos for that yet."
        (root / "ask-video").write_text(day)
        return ""
    if do == "delete":
        day = form.get("day", "")
        if not timelapse.DAY.fullmatch(day) or was.get("making") == day:
            return "That day can't be deleted right now."
        timelapse.delete(day)
        return ""
    if do == "photo":                     # waits for the camera, so the answer is what really happened
        (root / "ask-photo").touch()
        for _ in range(160):
            time.sleep(0.25)
            s = timelapse.status()
            if s and s.get("tried") != was.get("tried"):
                return s["error"] or ""
        (root / "ask-photo").unlink(missing_ok=True)
        return "The time lapse service isn't answering."
    return "That button isn't known."


def send(handler, path, ctype):
    """A file, or the part of it asked for. iPhones won't play a video without that."""
    try:
        f = open(path, "rb")
    except OSError:
        handler.send_error(404)
        return
    with f:
        size = os.fstat(f.fileno()).st_size
        first, last, part = 0, size - 1, re.fullmatch(r"bytes=(\d*)-(\d*)", handler.headers.get("Range") or "")
        if part and any(part.groups()):
            a, b = part.groups()
            first = int(a) if a else max(0, size - int(b))
            last = min(int(b), size - 1) if a and b else size - 1
            if first > last:
                handler.send_response(416)
                handler.send_header("Content-Range", "bytes */%d" % size)
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            handler.send_response(206)
            handler.send_header("Content-Range", "bytes %d-%d/%d" % (first, last, size))
        else:
            handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Content-Length", str(last - first + 1))
        handler.end_headers()
        f.seek(first)
        left = last - first + 1
        try:
            while left:
                b = f.read(min(left, 1 << 18))
                if not b:
                    break
                handler.wfile.write(b)
                left -= len(b)
        except OSError:                   # the phone moved on
            handler.close_connection = True


def get(handler, path):
    what = path[len("/timelapse"):].strip("/")
    if not what:
        handler._send(PAGE.encode())
    elif what == "state":
        handler._send(state().encode(), "application/json")
    elif what == "latest.jpg":
        send(handler, timelapse.ROOT / "latest.jpg", "image/jpeg")
    elif what.endswith(".mp4") and (what[:-4] in timelapse.LONG or timelapse.DAY.fullmatch(what[:-4])):
        send(handler, timelapse.film(what[:-4]), "video/mp4")
    else:
        handler.send_error(404)


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-title" content="Time lapse">
<title>Time lapse</title>
<style>
:root{--bg:#100f0d;--panel:#1b1917;--sunk:#232120;--rail:#37342f;--dust:#f0ebe0;--slate:#a39b8e;--sodium:#e8b93f;color-scheme:dark}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--dust);font:17px/1.45 system-ui,-apple-system,sans-serif;max-width:560px;margin:0 auto;padding:14px 16px calc(32px + env(safe-area-inset-bottom))}
a{color:var(--sodium)}:focus-visible{outline:3px solid var(--dust);outline-offset:2px;border-radius:6px}
header{display:flex;align-items:center;justify-content:space-between;min-height:44px;margin-bottom:10px}
h1{font-size:22px}h2{font-size:18px;margin-bottom:8px}
section{background:var(--panel);border-radius:14px;padding:16px;margin-bottom:16px}
img,video{display:block;width:100%;height:auto;border-radius:10px;background:var(--sunk)}
.hint,small{color:var(--slate);font-size:15px}.hint{margin:10px 0}.warn{color:var(--sodium);margin:10px 0}
button,input[type=number]{font:inherit;color:inherit;min-height:44px;border-radius:10px;border:1px solid var(--rail);background:var(--sunk);padding:8px 14px}
button{font-weight:600;cursor:pointer}button:disabled{opacity:.5}
.row{display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid var(--rail)}.row:last-child{border:0;padding-bottom:0}
.row>div{flex:1;min-width:0}.row small{display:block}
label{display:flex;align-items:center;gap:12px;min-height:44px;margin:8px 0}label span{flex:1}
input[type=checkbox]{width:24px;height:24px;accent-color:var(--sodium)}input[type=number]{width:92px;text-align:right}
form button{margin-top:10px}
@media (min-width:900px){body{max-width:760px}}
</style></head><body>
<header><h1>Time lapse</h1><a href="/">Displays</a></header>
<main><section id="cam"><p class="hint">Loading...</p></section><section id="film" hidden></section><section id="long" hidden></section><section id="days" hidden></section>
<section id="set" hidden><h2>Settings</h2><form>
<label><span>Take time-lapse photos</span><input type="checkbox" name="on"></label>
<label><span>Only in daylight, plus 45 minutes at dawn and dusk</span><input type="checkbox" name="daylight"></label>
<label><span>Minutes between photos</span><input type="number" name="every_min" min="1" max="60" inputmode="numeric"></label>
<label><span>Days to keep photos</span><input type="number" name="photo_days" min="1" max="3650" inputmode="numeric"></label>
<button>Save</button><p class="hint" id="said" role="status"></p></form>
<p class="hint">A day with 72 photos or more gets its own video after dark, or after midnight if photos go all night. Videos are kept until you delete them. Photos older than the days above are deleted, and drop out of the whole time lapse the next time you make it.</p></section></main>
<script>
"use strict";
const $=s=>document.querySelector(s);
function h(t,c,...k){const e=document.createElement(t);if(c)e.className=c;for(const x of k.flat())if(x!=null&&x!=="")e.append(x);return e}
const LONG={all:"Every photo",noon:"One a day, near noon"};
const name=d=>LONG[d]||new Date(d+"T12:00Z").toLocaleDateString("en-US",{weekday:"short",month:"short",day:"numeric",timeZone:"UTC"});
const when=t=>new Date(t*1000).toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
let filled=false,busy=false,note="",drawn="";
async function ask(o){const r=await fetch("/timelapse",{method:"POST",body:new URLSearchParams(o)});return r.ok?(await r.json()).error:"The Pi didn\u2019t answer. Try again."}
function button(t,f,off){const b=h("button","",t);b.type="button";b.disabled=!!off;b.onclick=f;return b}
function play(d){const v=h("video"),a=h("a","","Save this video");v.src=a.href=`/timelapse/${d.day}.mp4?${d.made}`;v.controls=v.autoplay=v.muted=true;v.setAttribute("playsinline","");a.download=`timelapse-${d.day}.mp4`;a.textContent="Download this video";
  $("#film").replaceChildren(h("h2","",name(d.day)),v,h("p","hint",a),LONG[d.day]?"":button("Delete this day",async()=>{if(!confirm(`Delete the video and photos from ${name(d.day)}? This can\u2019t be undone.`))return;note=await ask({do:"delete",day:d.day});$("#film").hidden=true;$("#film").replaceChildren();load()}));$("#film").hidden=false;$("#film").scrollIntoView({block:"nearest"})}
function draw(s){
  if(!s.set_up){$("#cam").replaceChildren(h("h2","","No camera yet"),h("p","hint","On the board\u2019s Pi, in the board folder, run ./timelapse.sh and the camera\u2019s address."));return}
  const key=JSON.stringify([s,busy,note]);if(key===drawn)return;drawn=key;
  const im=s.ok_at?h("img"):"";if(im){im.src="/timelapse/latest.jpg?"+s.ok_at;im.alt="Camera photo from "+when(s.ok_at)}
  $("#cam").replaceChildren(im,h("p","hint",s.ok_at?`Last photo ${when(s.ok_at)}.`:"No photo yet.",s.settings.on?"":" The time lapse is off."),s.error?h("p","warn",s.error):"",s.video_error?h("p","warn",s.video_error):"",note&&note!==s.error?h("p","warn",note):"",
    button(busy?"Taking it...":"Take a photo",async()=>{busy=true;note="";draw(s);try{note=await ask({do:"photo"})}catch{note="The Pi didn\u2019t answer. Try again."}busy=false;load()},busy));
  const len=n=>{n=Math.round(n/24);return n<60?`${Math.max(1,n)} sec`:`${Math.floor(n/60)} min ${n%60} sec`},make=k=>async()=>{note=await ask({do:"video",day:k});setTimeout(load,2500)},L=s.long;
  $("#long").hidden=!L.all.photos;if(L.all.photos)$("#long").replaceChildren(h("h2","","Whole time lapse"),h("p","hint",`${L.all.photos.toLocaleString("en-US")} photos since ${name(L.all.since)}. Make a video whenever you like. The photos keep going.`),...Object.keys(LONG).filter(k=>L[k].photos).map(k=>{const d={day:k,...L[k]};
    return h("div","row",h("div","",h("b","",LONG[k]),h("small","",`${len(d.photos)} long now`+(d.video?`. Made ${when(d.made)}, ${d.mb} MB`:""))),s.making===k?h("small","","Making video"):[button(d.video?"Remake":"Make video",make(k),s.making),d.video?button("Play",()=>play(d)):""])}));
  $("#days").hidden=false;$("#days").replaceChildren(h("h2","","Days"),...(s.days.length?s.days.slice(0,60).map(d=>h("div","row",h("div","",h("b","",name(d.day)),h("small","",[d.photos?d.photos.toLocaleString("en-US")+" photos":"",d.video?d.mb+" MB video":""].filter(Boolean).join(", "))),
    s.making===d.day?h("small","","Making video"):[d.photos?button(d.video?"Remake":"Make video",async()=>{note=await ask({do:"video",day:d.day});setTimeout(load,2500)},s.making):"",d.video?button("Play",()=>play(d)):""])):[h("p","hint","The first video is made after the first day of photos.")]));
  $("#set").hidden=false;if(!filled){filled=true;for(const e of $("form").elements)if(e.name)e.type==="checkbox"?e.checked=s.settings[e.name]:e.value=s.settings[e.name]}
}
$("form").onsubmit=async e=>{e.preventDefault();const f={do:"save"};for(const x of e.target.elements)if(x.name&&(x.type!=="checkbox"||x.checked))f[x.name]=x.value;$("#said").textContent=await ask(f)||"Saved";load()};
async function load(){try{const r=await fetch("/timelapse/state");if(!r.ok)throw 0;draw(await r.json())}catch{if(!drawn)$("#cam").replaceChildren(h("p","","The Pi didn\u2019t answer. Trying again."))}}
load();setInterval(()=>{if(!document.hidden&&!busy)load()},10000);document.addEventListener("visibilitychange",()=>{if(!document.hidden)load()});
</script></body></html>"""

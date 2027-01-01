#!/usr/bin/env python3
"""timelapsepage.py: the camera's page on the panel, at /timelapse."""
import datetime as dt
import json
import os
import re
import time

import timelapse


def name(key):
    """What a video is called on the page."""
    if key in ("all", "noon"):
        return {"all": "Since the start", "noon": "One a day, near noon"}[key]
    nice = lambda d, f="%b %-d": d.strftime(f)
    if key[0] == "y":
        return key[1:]
    if key[0] == "m":
        return nice(dt.date.fromisoformat(key[1:] + "-01"), "%B %Y")
    if key[0] == "w":
        first = dt.date.fromisoformat(key[1:])
        return "%s to %s" % (nice(first), nice(first + dt.timedelta(days=6)))
    return nice(dt.date.fromisoformat(key), "%a, %b %-d")


def state():
    s, conf = timelapse.status(), timelapse.settings()
    got = timelapse.videos(dt.datetime.now().astimezone(), conf) if s else []
    return json.dumps({"set_up": bool(s), **s, "settings": conf, "videos": [{**v, "name": name(v["key"])} for v in got]})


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
        if not timelapse.KEY.fullmatch(day) or not timelapse.picked(day):
            return "There are no photos for that yet."
        (root / "ask-video").write_text(day)
        return ""
    if do in ("delete-video", "delete-day"):
        day = form.get("day", "")
        if not (timelapse.KEY if do == "delete-video" else timelapse.DAY).fullmatch(day) or was.get("making") == day:
            return "That can't be deleted right now."
        if do == "delete-video":
            timelapse.film(day).unlink(missing_ok=True)
        else:
            timelapse.delete_day(day)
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
    elif what.endswith(".mp4") and timelapse.KEY.fullmatch(what[:-4]):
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
h1{font-size:22px}h3{font-size:16px;margin:16px 0 4px}h2{font-size:18px;margin-bottom:8px}
section{background:var(--panel);border-radius:14px;padding:16px;margin-bottom:16px}
img,video{display:block;width:100%;height:auto;border-radius:10px;background:var(--sunk)}
.hint,small{color:var(--slate);font-size:15px}.hint{margin:10px 0}.warn{color:var(--sodium);margin:10px 0}
button{font:inherit;color:inherit;min-height:44px;border-radius:10px;border:1px solid var(--rail);background:var(--sunk);padding:8px 14px}
button{font-weight:600;cursor:pointer}button:disabled{opacity:.5}
.seg{display:flex;gap:6px;margin-bottom:4px}.seg button{flex:1;padding:8px 2px}.seg [aria-pressed=true]{background:var(--sodium);color:var(--bg);border-color:var(--sodium)}
.acts{display:flex;flex-wrap:wrap;gap:10px}.row{display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid var(--rail)}.row:last-child{border:0;padding-bottom:0}
.row>div{flex:1;min-width:0}.row small{display:block}
label{display:flex;align-items:center;gap:12px;min-height:44px;margin:8px 0}label span{flex:1}
input[type=checkbox]{width:24px;height:24px;accent-color:var(--sodium)}
form button{margin-top:10px}
@media (min-width:900px){body{max-width:760px}}
</style></head><body>
<header><h1>Time lapse</h1><a href="/">Displays</a></header>
<main><section id="cam"><p class="hint">Loading...</p></section><section id="film" hidden></section><section id="vids" hidden></section>
<section id="set" hidden><h2>Settings</h2><form>
<label><span>Take time-lapse photos</span><input type="checkbox" name="on"></label>
<label><span>Only in daylight, plus 45 minutes at dawn and dusk</span><input type="checkbox" name="daylight"></label>
<h3>Time lapses to make</h3>
<label><span>Each day</span><input type="checkbox" name="make_day"></label>
<label><span>Each week</span><input type="checkbox" name="make_week"></label>
<label><span>Each month</span><input type="checkbox" name="make_month"></label>
<label><span>Each year, and everything since the start</span><input type="checkbox" name="make_year"></label>
<label><span>One photo a day, near noon</span><input type="checkbox" name="make_noon"></label>
<p class="hint" id="pace"></p>
<button>Save</button><p class="hint" id="said" role="status"></p></form>
<p class="hint">Photos are kept for 400 days, so a whole year is there when it ends. Videos are kept until you delete them.</p></section></main>
<script>
"use strict";
const $=s=>document.querySelector(s);
function h(t,c,...k){const e=document.createElement(t);if(c)e.className=c;for(const x of k.flat())if(x!=null&&x!=="")e.append(x);return e}
const KINDS=[["day","Day","Every photo that day."],["week","Week","One photo every 10 minutes."],["month","Month","One every half hour."],["year","Year","One every half hour."],["all","All","Everything since you started: one photo every half hour, or one a day."]];
let tab="day";
const PACE={day:1,week:10,month:30,year:30,noon:30};
function pace(){const f=$("form").elements,on=Object.keys(PACE).filter(k=>f["make_"+k].checked),n=Math.min(...on.map(k=>PACE[k]));
  $("#pace").textContent=!on.length?"Pick at least one.":on.join()==="noon"?"That takes a few photos around noon each day.":`That takes a photo every ${n===1?"minute":n+" minutes"}.`}
const when=t=>new Date(t*1000).toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
let filled=false,busy=false,note="",drawn="";
async function ask(o){const r=await fetch("/timelapse",{method:"POST",body:new URLSearchParams(o)});return r.ok?(await r.json()).error:"The Pi didn\u2019t answer. Try again."}
function button(t,f,off){const b=h("button","",t);b.type="button";b.disabled=!!off;b.onclick=f;return b}
function play(d){const gone=(what,sure)=>async()=>{if(!confirm(sure))return;note=await ask({do:what,day:d.key});$("#film").hidden=true;$("#film").replaceChildren();load()};
  const v=h("video"),a=h("a","","Save this video");v.src=a.href=`/timelapse/${d.key}.mp4?${d.made}`;v.controls=v.autoplay=v.muted=true;v.setAttribute("playsinline","");a.download=`timelapse-${d.key}.mp4`;a.textContent="Download this video";
  $("#film").replaceChildren(h("h2","",d.name),v,h("p","hint",a),h("div","acts",button("Delete video",gone("delete-video",`Delete the video for ${d.name}? `+(d.photos?"Your photos stay, so you can make it again.":"Its photos are already gone, so you can\u2019t make it again."))),
    d.kind==="day"&&d.photos?button("Delete video and photos",gone("delete-day",`Delete the video and all the photos from ${d.name}? This can\u2019t be undone, and longer time lapses will skip that day the next time they\u2019re made.`)):""));$("#film").hidden=false;$("#film").scrollIntoView({block:"nearest"})}
function draw(s){
  if(!s.set_up){$("#cam").replaceChildren(h("h2","","No camera yet"),h("p","hint","On the board\u2019s Pi, in the board folder, run ./timelapse.sh and the camera\u2019s address."));return}
  const key=JSON.stringify([s,busy,note]);if(key===drawn)return;drawn=key;
  const im=s.ok_at?h("img"):"";if(im){im.src="/timelapse/latest.jpg?"+s.ok_at;im.alt="Camera photo from "+when(s.ok_at)}
  $("#cam").replaceChildren(im,h("p","hint",s.ok_at?`Last photo ${when(s.ok_at)}.`:"No photo yet.",s.settings.on?"":" The time lapse is off."),s.error?h("p","warn",s.error):"",s.video_error?h("p","warn",s.video_error):"",note&&note!==s.error?h("p","warn",note):"",
    button(busy?"Taking it...":"Take a photo",async()=>{busy=true;note="";draw(s);try{note=await ask({do:"photo"})}catch{note="The Pi didn\u2019t answer. Try again."}busy=false;load()},busy));
  const len=n=>{n=Math.round(n/24);return n<60?`${Math.max(1,n)} sec`:`${Math.floor(n/60)} min ${n%60} sec`},M=s.settings.make,tabs=KINDS.filter(([k])=>M.includes(k)||s.videos.some(v=>v.kind===k)||k==="all"&&(M.includes("year")||M.includes("noon"))),K=tabs.find(k=>k[0]===tab)||tabs[0];tab=K[0];const list=s.videos.filter(v=>v.kind===tab).slice(0,60);
  const row=d=>h("div","row",h("div","",h("b","",d.name),h("small","",[d.photos?`${len(d.photos)} long${d.over?"":" so far"}`:"",d.video?`${d.mb} MB`:""].filter(Boolean).join(", "))),
    s.making===d.key?h("small","","Making video"):[d.photos?button(d.video?"Remake":"Make video",async()=>{note=await ask({do:"video",day:d.key});setTimeout(load,2500)},s.making):"",d.video?button("Play",()=>play(d)):""]);
  const seg=h("div","seg",tabs.map(([k,t])=>{const b=button(t,()=>{tab=k;drawn="";draw(s)});b.setAttribute("aria-pressed",String(k===tab));return b}));seg.setAttribute("role","group");seg.setAttribute("aria-label","Which videos");
  $("#vids").hidden=false;$("#vids").replaceChildren(h("h2","","Videos"),seg,h("p","hint",K[2]+(tab==="all"?" Make it again any time to add what\u2019s new.":" Made by itself when it\u2019s over, if it comes to 3 seconds or more.")),...list.map(row),list.length?"":h("p","hint","No photos yet."));
  $("#set").hidden=false;if(!filled){filled=true;for(const e of $("form").elements)if(e.name)e.checked=e.name.startsWith("make_")?s.settings.make.includes(e.name.slice(5)):s.settings[e.name];pace()}
}
$("form").onchange=pace;
$("form").onsubmit=async e=>{e.preventDefault();const f={do:"save"};for(const x of e.target.elements)if(x.name&&(x.type!=="checkbox"||x.checked))f[x.name]=x.value;$("#said").textContent=await ask(f)||"Saved";load()};
async function load(){try{const r=await fetch("/timelapse/state");if(!r.ok)throw 0;draw(await r.json())}catch{if(!drawn)$("#cam").replaceChildren(h("p","","The Pi didn\u2019t answer. Trying again."))}}
load();setInterval(()=>{if(!document.hidden&&!busy)load()},10000);document.addEventListener("visibilitychange",()=>{if(!document.hidden)load()});
</script></body></html>"""

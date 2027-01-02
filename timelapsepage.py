#!/usr/bin/env python3
"""timelapsepage.py: the camera's page on the panel, at /timelapse."""
import datetime as dt
import io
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


NAME = re.compile(r"\d{9,11}-\d{6}")


def album():
    """Every day with photos: its date, how many, and one to show for it. The page sorts them into folders."""
    out = []
    for day in timelapse.days():
        try:
            each, _, cover = timelapse.count(day)
        except OSError:
            continue
        if cover:
            out.append([day, each[day], cover[:-4]])
    return out


def thumb(path):
    """A small copy, so an hour of photos isn't 12 MB."""
    from PIL import Image
    with Image.open(path) as im:
        im.draft("RGB", (480, 480))       # lets the decoder skip most of the work
        im.thumbnail((480, 480))
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=75)
    return out.getvalue()


def look(handler, what):
    """The photos page and what it shows: photos, photos/all.json, photos/DAY.json, photos/DAY/NAME.jpg, thumbs/DAY/NAME.jpg"""
    bits = what.split("/")
    if what == "photos":
        handler._send(PHOTOS.encode())
        return
    if what == "photos/all.json":
        handler._send(json.dumps(album()).encode(), "application/json")
        return
    if len(bits) == 2 and bits[0] == "photos" and bits[1].endswith(".json") and timelapse.DAY.fullmatch(bits[1][:-5]):
        handler._send(json.dumps([p.stem for p in timelapse.photos(bits[1][:-5])]).encode(), "application/json")
        return
    if len(bits) == 3 and timelapse.DAY.fullmatch(bits[1]) and bits[2].endswith(".jpg") and NAME.fullmatch(bits[2][:-4]):
        path = timelapse.ROOT / "photos" / bits[1] / bits[2]
        if bits[0] == "photos":
            send(handler, path, "image/jpeg", "private, max-age=604800")
            return
        try:
            small = thumb(path)
        except (OSError, ValueError):
            handler.send_error(404)
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "image/jpeg")
        handler.send_header("Cache-Control", "private, max-age=604800")
        handler.send_header("Content-Length", str(len(small)))
        handler.end_headers()
        handler.wfile.write(small)
        return
    handler.send_error(404)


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
    if do in ("delete-video", "delete-day"):      # videos can come several at once, with commas
        keys = form.get("day", "").split(",") if do == "delete-video" else [form.get("day", "")]
        want = timelapse.KEY if do == "delete-video" else timelapse.DAY
        if not all(want.fullmatch(k) for k in keys) or was.get("making") in keys:
            return "That can't be deleted right now."
        for k in keys:
            if do == "delete-video":
                timelapse.film(k).unlink(missing_ok=True)
            else:
                timelapse.delete_day(k)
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


def send(handler, path, ctype, cache="no-cache"):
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
        handler.send_header("Cache-Control", cache)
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
    elif what.split("/")[0] in ("photos", "thumbs"):
        look(handler, what)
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
.btn{display:inline-flex;align-items:center;min-height:44px;border-radius:10px;border:1px solid var(--rail);background:var(--sunk);color:inherit;font-weight:600;text-decoration:none;padding:8px 14px}.tabs{display:flex;gap:4px;border-bottom:1px solid var(--rail);margin-bottom:16px}.tabs a{flex:1;text-align:center;min-height:44px;padding:9px 4px;color:var(--slate);font-weight:600;text-decoration:none;border-bottom:3px solid transparent}.tabs [aria-current]{color:var(--dust);border-color:var(--sodium)}
main:not([data-at=videos])>#made,main[data-at=videos]>#cam,main[data-at=videos]>#vids,main[data-at=videos]>#set{display:none}
.acts{display:flex;flex-wrap:wrap;gap:10px}.row{display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid var(--rail)}.row:last-child{border:0;padding-bottom:0}
.row>div{flex:1;min-width:0}.row small{display:block}
label{display:flex;align-items:center;gap:12px;min-height:44px;margin:8px 0}label span{flex:1}
input[type=checkbox]{width:24px;height:24px;accent-color:var(--sodium)}
form button{margin-top:10px}
@media (min-width:900px){body{max-width:760px}}
</style></head><body>
<header><h1>Time lapse</h1><a href="/">Displays</a></header>
<div class="tabs" role="navigation" aria-label="Time lapse pages"><a href="#" id="t-home">Time lapse</a><a href="#videos" id="t-videos">Videos</a><a href="/timelapse/photos">Photos</a></div>
<main><section id="cam"><p class="hint">Loading...</p></section><section id="film" hidden></section><section id="vids" hidden></section><section id="made"><p class="hint">Loading...</p></section>
<section id="set" hidden><h2>Settings</h2><form>
<label><span>Take time-lapse photos</span><input type="checkbox" name="on"></label>
<label><span>Only in daylight, plus 45 minutes at dawn and dusk</span><input type="checkbox" name="daylight"></label>
<label><span>Hide the camera's name in videos</span><input type="checkbox" name="hide_name"></label>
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
const KINDS=[["day","Day","Every photo that day."],["week","Week","One photo every 10 minutes."],["month","Month","One photo every half hour from 8 AM to 4 PM, so every day matches and none are dark."],["year","Year","One photo every half hour from 8 AM to 4 PM, so every day matches and none are dark."],["all","All","Everything since you started: one photo every half hour from 8 AM to 4 PM, or one a day."]];
let tab="day";
const PACE={day:1,week:10,month:30,year:30,noon:30};
function pace(){const f=$("form").elements,on=Object.keys(PACE).filter(k=>f["make_"+k].checked),n=Math.min(...on.map(k=>PACE[k]));
  $("#pace").textContent=!on.length?"Pick at least one.":on.join()==="noon"?"That takes a few photos around noon each day.":`That takes a photo every ${n===1?"minute":n+" minutes"}.`}
const when=t=>new Date(t*1000).toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
let filled=false,busy=false,note="",drawn="";const chosen=new Set();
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
  $("#vids").hidden=false;$("#vids").replaceChildren(h("h2","","Make a video"),seg,h("p","hint",K[2]+(tab==="all"?" Make it again any time to add what\u2019s new.":" Made by itself when it\u2019s over, if it comes to 3 seconds or more.")),...list.map(row),list.length?"":h("p","hint","No photos yet."));
  made(s);
  $("#set").hidden=false;if(!filled){filled=true;for(const e of $("form").elements)if(e.name)e.checked=e.name.startsWith("make_")?s.settings.make.includes(e.name.slice(5)):s.settings[e.name];pace()}
}
const LABEL={day:"Day",week:"Week",month:"Month",year:"Year",all:"Since the start"};
function made(s){
  const got=s.videos.filter(v=>v.video).sort((a,b)=>b.made-a.made),can=got.filter(v=>v.key!==s.making);
  for(const k of chosen)if(!can.some(v=>v.key===k))chosen.delete(k);
  const again=()=>made(s),mb=n=>n>=1000?(n/1000).toFixed(1)+" GB":Math.round(n*10)/10+" MB",n=chosen.size,lost=got.filter(v=>chosen.has(v.key)&&!v.photos).length;
  const wipe=button(n?`Delete ${n} video${n>1?"s":""}`:"Delete",async()=>{if(!confirm(`Delete ${n} video${n>1?"s":""}? Your photos stay.`+(lost?` ${lost} can\u2019t be made again, because the photos are already gone.`:"")))return;
    note=await ask({do:"delete-video",day:[...chosen].join(",")});if(!note)chosen.clear();$("#film").hidden=true;$("#film").replaceChildren();drawn="";load()},!n);
  const row=v=>{const c=h("input");c.type="checkbox";c.checked=chosen.has(v.key);c.disabled=v.key===s.making;c.setAttribute("aria-label",`Select ${v.name}`);c.onchange=()=>{c.checked?chosen.add(v.key):chosen.delete(v.key);again()};
    return h("div","row",c,h("div","",h("b","",v.name),h("small","",`${LABEL[v.kind]}, ${mb(v.mb)}. Made ${when(v.made)}`)),v.key===s.making?h("small","","Remaking"):button("Play",()=>play(v)))};
  $("#made").replaceChildren(h("h2","","Your videos"),note?h("p","warn",note):"",got.length?h("p","hint",`${got.length} video${got.length>1?"s":""}, ${mb(got.reduce((a,v)=>a+v.mb,0))}. Deleting one leaves its photos alone.`):h("p","hint","No videos yet. Make one on the Time lapse tab, or wait for the first day to finish."),
    got.length?h("div","acts",button(n===can.length&&n?"Clear":"Select all",()=>{const all=n===can.length;chosen.clear();if(!all)for(const v of can)chosen.add(v.key);again()},!can.length),wipe):"",...got.map(row));
}
function at(){const v=location.hash==="#videos";$("main").dataset.at=v?"videos":"home";$("#t-videos").toggleAttribute("aria-current",v);$("#t-home").toggleAttribute("aria-current",!v);$("#film").hidden=true;$("#film").replaceChildren();scrollTo(0,0)}
addEventListener("hashchange",at);at();
$("form").onchange=pace;
$("form").onsubmit=async e=>{e.preventDefault();const f={do:"save"};for(const x of e.target.elements)if(x.name&&(x.type!=="checkbox"||x.checked))f[x.name]=x.value;$("#said").textContent=await ask(f)||"Saved";load()};
async function load(){try{const r=await fetch("/timelapse/state");if(!r.ok)throw 0;draw(await r.json())}catch{if(!drawn)$("#cam").replaceChildren(h("p","","The Pi didn\u2019t answer. Trying again."))}}
load();setInterval(()=>{if(!document.hidden&&!busy)load()},10000);document.addEventListener("visibilitychange",()=>{if(!document.hidden)load()});
</script></body></html>"""


PHOTOS = (r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Time-lapse photos</title>
<style>
""" + PAGE[PAGE.index(":root{"):PAGE.index("</style>")] + r"""
nav{display:flex;flex-wrap:wrap;gap:4px 8px;margin-bottom:12px}nav a,nav b{display:inline-flex;align-items:center;min-height:36px}nav a::after{content:"/";color:var(--slate);margin-left:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}
.grid a{color:inherit;text-decoration:none;background:var(--panel);border-radius:12px;overflow:hidden;display:block}
.grid img{aspect-ratio:16/9;object-fit:cover;border-radius:0}.grid span{display:block;padding:8px 10px 10px}.grid small{display:block}
.grid.small{grid-template-columns:repeat(auto-fill,minmax(104px,1fr));gap:8px}.grid.small span{padding:4px 8px 6px;font-size:15px}
.acts{margin-top:12px}.acts .off{opacity:.4;pointer-events:none}
</style></head><body>
<header><h1>Photos</h1><a href="/">Displays</a></header>
<div class="tabs" role="navigation" aria-label="Time lapse pages"><a href="/timelapse">Time lapse</a><a href="/timelapse#videos">Videos</a><a href="/timelapse/photos" aria-current="page">Photos</a></div>
<nav aria-label="Folders"></nav><main><p class="hint">Loading...</p></main>
<script>
"use strict";
// The address says where you are: #2027-01/2027-01-03/2027-01-05/13/1799172000-130000, for month, week, day, hour and photo.
const $=s=>document.querySelector(s),days={};let all=null;
function h(t,c,...k){const e=document.createElement(t);if(c)e.className=c;for(const x of k.flat())if(x!=null&&x!=="")e.append(x);return e}
const fmt=(d,o)=>new Date(d+"T12:00Z").toLocaleDateString("en-US",{...o,timeZone:"UTC"});
const month=m=>fmt(m+"-01",{month:"long",year:"numeric"}),plus=(d,n)=>new Date(Date.parse(d+"T12:00Z")+n*864e5).toISOString().slice(0,10);
const week=d=>plus(d,-new Date(d+"T12:00Z").getUTCDay()),md={month:"short",day:"numeric"},weekName=w=>`${fmt(w,md)} to ${fmt(plus(w,6),md)}`,dayName=d=>fmt(d,{weekday:"short",...md});
const hour=n=>`${n%12||12} ${n<12?"AM":"PM"}`,hourOf=p=>+p.slice(-6,-4),time=p=>`${hourOf(p)%12||12}:${p.slice(-4,-2)} ${hourOf(p)<12?"AM":"PM"}`;
const many=n=>n.toLocaleString("en-US")+(n===1?" photo":" photos");
function card(to,day,cover,title,sub){const a=h("a"),i=h("img");a.href="#"+to;i.loading="lazy";i.alt="";i.src=`/timelapse/thumbs/${day}/${cover}.jpg`;a.append(i,h("span","",title,sub?h("small","",sub):""));return a}
function folders(rows,key,to,name){const g=new Map();for(const r of rows){const k=key(r[0]);if(!g.has(k))g.set(k,[]);g.get(k).push(r)}
  return h("div","grid",[...g].reverse().map(([k,v])=>{const mid=v[v.length>>1];return card(to+k,mid[0],mid[2],name(k),many(v.reduce((a,r)=>a+r[1],0)))}))}
async function get(u){const r=await fetch(u);if(!r.ok)throw 0;return r.json()}
async function show(){
  const at=location.hash,[m,w,d,hr,pic]=at.slice(1).split("/").map(decodeURIComponent),names=[["","All"],m&&[m,month(m)],w&&[`${m}/${w}`,weekName(w)],d&&[`${m}/${w}/${d}`,dayName(d)],hr&&[`${m}/${w}/${d}/${hr}`,hour(+hr)],pic&&["",time(pic)]].filter(Boolean);
  try{
    all=all&&m?all:await get("/timelapse/photos/all.json");
    let body;
    if(!all.length)body=h("p","hint","No photos yet.");
    else if(!m)body=folders(all,x=>x.slice(0,7),"",month);
    else if(!w)body=folders(all.filter(r=>r[0].startsWith(m)),week,m+"/",weekName);
    else if(!d)body=folders(all.filter(r=>r[0].startsWith(m)&&week(r[0])===w),x=>x,`${m}/${w}/`,dayName);
    else{
      const got=days[d]&&pic?days[d]:days[d]=await get(`/timelapse/photos/${d}.json`),base=`${m}/${w}/${d}/`;
      if(!hr){const g=new Map();for(const p of got){const k=hourOf(p);if(!g.has(k))g.set(k,[]);g.get(k).push(p)}
        body=h("div","grid",[...g].map(([k,v])=>card(base+k,d,v[v.length>>1],hour(k),many(v.length))))}
      else if(!pic)body=h("div","grid small",got.filter(p=>hourOf(p)===+hr).map(p=>card(`${base}${hr}/${p}`,d,p,time(p))));
      else{const i=got.indexOf(pic),im=h("img"),src=`/timelapse/photos/${d}/${pic}.jpg`,dl=h("a","btn","Download");im.src=dl.href=src;im.alt=`Photo from ${dayName(d)} at ${time(pic)}`;dl.download=`timelapse-${d}-${pic.slice(-6)}.jpg`;
        const step=(t,p,id)=>{const a=h("a","btn"+(p?"":" off"),t);a.id=id;if(p){a.href=`#${base}${hourOf(p)}/${p}`;a.onclick=e=>{e.preventDefault();location.replace(a.href)}}else a.setAttribute("aria-disabled","true");return a};
        body=h("section","",im,h("p","hint",`${dayName(d)}, ${time(pic)}`),h("div","acts",step("Earlier",got[i-1],"prev"),step("Later",got[i+1],"next"),dl))}
    }
    if(at!==location.hash)return;
    $("nav").replaceChildren(...names.map(([to,t],i)=>{if(i===names.length-1)return h("b","",t);const a=h("a","",t);a.href="#"+to;return a}));
    $("main").replaceChildren(body);if(!pic)scrollTo(0,0);
  }catch{$("main").replaceChildren(h("p","hint","Couldn\u2019t load the photos. Go back and try again."))}
}
addEventListener("hashchange",show);addEventListener("keydown",e=>{const b={ArrowLeft:"#prev",ArrowRight:"#next"}[e.key];if(b)$(b)?.click()});show();
</script></body></html>""")

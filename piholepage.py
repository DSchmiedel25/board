#!/usr/bin/env python3
"""piholepage.py: one page for every Pi-hole in the house, at /pihole on the panel."""
import json
import os
import threading
import time

import pihole

try:
    from config import PIHOLE_HOST, PIHOLE_PASSWORD, PIHOLE2_HOST, PIHOLE2_PASSWORD
except ImportError:
    PIHOLE_HOST = PIHOLE_PASSWORD = PIHOLE2_HOST = PIHOLE2_PASSWORD = ""

KEEP = 15                    # seconds; several phones on the page cost one read
_lock, _last = threading.Lock(), [0.0, ""]


def stats():
    with _lock:
        if not _last[1] or time.monotonic() - _last[0] > KEEP:
            pair = [(PIHOLE_HOST, PIHOLE_PASSWORD), (PIHOLE2_HOST, PIHOLE2_PASSWORD)]
            got = pihole.together(pair)
            for p, name in zip(got["parts"], [n for n, a in zip(("Main", "Second"), pair) if a[0]]):
                p["name"] = name
            _last[:] = [time.monotonic(), json.dumps(got)]
        return _last[1]


def icon():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pihole-icon.png"), "rb") as f:
        return f.read()


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-title" content="Pi-hole">
<link rel="apple-touch-icon" href="/pihole/icon.png">
<link rel="icon" type="image/png" href="/pihole/icon.png">
<title>Pi-hole</title>
<style>
:root{--bg:#100f0d;--panel:#1b1917;--sunk:#232120;--rail:#37342f;--dust:#f0ebe0;--slate:#a39b8e;--sodium:#e8b93f;--red:#e8756c;--green:#5fbf5a;--rest:#5b7f8a}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--dust);font:17px/1.45 system-ui,-apple-system,sans-serif;max-width:560px;margin:0 auto;padding:14px 16px calc(32px + env(safe-area-inset-bottom))}
a{color:var(--sodium)}a:focus-visible,#chart:focus-visible{outline:3px solid var(--dust);outline-offset:2px;border-radius:6px}
header{display:flex;align-items:center;justify-content:space-between;min-height:44px;margin-bottom:10px}
h1{font-size:22px}h2{font-size:18px;margin-bottom:8px}
section{background:var(--panel);border-radius:14px;padding:16px;margin-bottom:16px}
.big{font-size:52px;font-weight:700;line-height:1;letter-spacing:-.02em}
.hint,small{color:var(--slate);font-size:15px}
.facts{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:16px}
.facts b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
#chart{display:block;width:100%;height:130px;touch-action:pan-y}
.key{display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:8px}.key i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.row{display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px solid var(--rail)}
.row:last-child{border:0;padding-bottom:0}.row>div{flex:1;min-width:0;overflow-wrap:anywhere}.row small{display:block}
.row b{font-variant-numeric:tabular-nums}
.dot{flex:none;width:12px;height:12px;border-radius:50%;background:var(--green)}.dot.bad{background:var(--red);border-radius:2px}.dot.off{background:none;border:3px solid var(--sodium)}
.bar{height:5px;border-radius:3px;background:var(--rest);margin-top:5px;min-width:3px}.stopped .bar{background:var(--green)}
.warn{color:var(--sodium);margin-top:12px}
@media (min-width:900px){body{max-width:1000px}main{columns:2;column-gap:16px}section{break-inside:avoid}}
</style></head><body>
<header><h1>Pi-hole</h1><a href="/">Displays</a></header>
<main id="m"><section><p class="hint">Loading...</p></section></main>
<script>
"use strict";
const $=s=>document.querySelector(s),n=x=>Math.round(x).toLocaleString("en-US");
function h(t,c,...k){const e=document.createElement(t);if(c)e.className=c;for(const x of k.flat())if(x!=null&&x!=="")e.append(x);return e}
let at=null,last=null;
const clock=t=>new Date(t*1000).toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit"});
function chart(H){
  const W=520,T=130,S="http://www.w3.org/2000/svg",g=document.createElementNS(S,"svg"),most=Math.max(1,...H.map(x=>x[1])),w=W/Math.max(1,H.length);
  g.id="chart";g.setAttribute("viewBox",`0 0 ${W} ${T}`);g.setAttribute("preserveAspectRatio","none");g.setAttribute("role","img");g.setAttribute("aria-label","Lookups every half hour over the last day");
  const bar=(x,y,ht,c,o)=>{const r=document.createElementNS(S,"rect");r.setAttribute("x",x);r.setAttribute("y",y);r.setAttribute("width",Math.max(1,w-2));r.setAttribute("height",ht);r.setAttribute("fill",c);if(o)r.setAttribute("opacity",o);g.append(r)};
  H.forEach(([,a,b],i)=>{const A=(a-b)/most*(T-2),B=b/most*(T-2),dim=at!=null&&at!==i?.45:0;if(A>0)bar(i*w,T-A-B-(B?1:0),A,"#5b7f8a",dim);if(B>0)bar(i*w,T-B,B,"#5fbf5a",dim)});
  const pick=e=>{const r=g.getBoundingClientRect(),i=Math.max(0,Math.min(H.length-1,Math.floor((e.clientX-r.left)/r.width*H.length)));if(i!==at){at=i;draw(last)}};
  g.addEventListener("pointermove",pick);g.addEventListener("pointerdown",pick);
  return g;
}
function list(title,rows,cls,none){const top=rows.length?rows[0][1]:1;
  return h("section",cls,h("h2","",title),rows.length?rows.map(([k,v])=>{const b=h("div","bar");b.style.width=100*v/top+"%";return h("div","row",h("div","",k,b),h("b","",n(v)))}):h("p","hint",none))}
function draw(d){
  last=d;const up=d.parts.filter(p=>p.ok),H=d.history;if(at!=null&&at>=H.length)at=null;
  const S=[];
  if(!d.parts.length)S.push(h("section","",h("h2","","No Pi-hole set up"),h("p","hint","On the board's Pi, run python3 pihole.py with its address.")));
  else{
    if(up.length){
      const sel=at!=null?H[at]:null,key=(c,t)=>{const i=h("i");i.style.background=c;return h("span","",i,t)};
      S.push(h("section","",h("div","big",(d.pct<10?d.pct.toFixed(1):Math.round(d.pct))+"%"),h("p","","of lookups blocked in the last 24 hours"),
        h("div","facts",[["Blocked",d.blocked],["Lookups",d.total],["Devices",d.devices]].map(([k,v])=>h("div","",h("small","",k),h("b","",n(v)))))));
      S.push(h("section","",h("h2","","Last 24 hours"),chart(H),h("div","key hint",key("#5fbf5a","Blocked"),key("#5b7f8a","Allowed"),h("span","",sel?`${clock(sel[0])}: ${n(sel[2])} of ${n(sel[1])} blocked`:H.length?`${clock(H[0][0])} to now. Tap a bar for its numbers.`:"Nothing yet."))));
    }
    const sizes=up.map(p=>p.lists),apart=up.length>1&&Math.max(...sizes)-Math.min(...sizes)>.02*Math.max(...sizes);
    S.push(h("section","",h("h2","",d.parts.length>1?"Each Pi-hole":"The Pi-hole"),d.parts.map(p=>{const a=h("a","","Open");a.href="http://"+p.address+"/admin/";a.target="_blank";a.rel="noopener";
      return h("div","row",h("i","dot"+(!p.ok?" bad":p.on?"":" off")),h("div","",h("b","",p.name),h("small","",p.ok?`${p.on?"Blocking":"Blocking is paused"}. ${d.total?Math.round(100*p.total/d.total):0}% of lookups, ${n(p.lists)} sites on its lists.`:p.why+".")),a)}),
      up.length&&up.length<d.parts.length?h("p","warn","The numbers above are only from the one that answered."):"",
      apart?h("p","warn","Their lists don\u2019t match. They\u2019re copied every night around 4:20 AM."):""));
    if(up.length)S.push(list("Blocked most",d.stopped,"stopped","Nothing blocked yet."),list("Visited most",d.sites,"","Nothing yet."),list("Busiest devices",d.busiest,"","Nothing yet."));
  }
  $("#m").replaceChildren(...S);
}
async function load(){try{const r=await fetch("/pihole/stats");if(!r.ok)throw 0;draw(await r.json())}catch{if(!last)$("#m").replaceChildren(h("section","",h("p","","The board didn\u2019t answer. Trying again.")))}}
load();setInterval(()=>{if(!document.hidden)load()},30000);document.addEventListener("visibilitychange",()=>{if(!document.hidden)load()});
</script></body></html>"""

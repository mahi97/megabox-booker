"""Self-contained HTML ranking page: seat-score heat map + the top-N arrangements as mini maps."""
from __future__ import annotations

import html
import json
from datetime import datetime

from .hall import label
from .ranking import Ranker


def build_data(r: Ranker, top: int = 60, title: str = "", subtitle: str = "") -> dict:
    h = r.hall
    items = r.auto_list[:top] if getattr(r, "auto_list", None) and len(r.auto_list) >= min(top, 1) else \
        r.search(r.usable, set(h.seats), top, click=True)
    seats = [{"k": label(k), "x": s.x, "y": s.y, "s": r.scores.get(k, 0), "cls": s.cls,
              "u": k in r.usable} for k, s in h.seats.items()]
    p = r.prefs
    return {
        "title": title or f"{h.name or 'Hall'} - {r.n} ticket{'s' if r.n > 1 else ''}",
        "subtitle": subtitle, "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "seats": seats, "source": getattr(r, "score_source", ""),
        "prefs": {"count": r.n, "group_penalty": p.group_penalty, "spread_weight": p.spread_weight,
                  "gap_weight": p.gap_weight, "sizes": p.sizes, "max_singles": p.max_singles,
                  "min_spread": round(r.min_spread, 3)},
        "top": [{"rank": i + 1, "label": c["label"], "shape": c["shape"], "value": c["value"], "score": c["score"],
                 "spread": c["spread"], "trapped": c["trapped"], "groups": c["groups"],
                 "seats": [label(k) for k in c["seats"]], "clicks": [label(k) for k in c.get("clicks", [])]}
                for i, c in enumerate(items)],
    }


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Seat Ranking</title>
<style>
:root{--bg:#f6f7f9;--panel:#fff;--line:#d9dee5;--fg:#18202b;--muted:#5d6b7c;--acc:#0f8b74;--hi:#0f8b74;--seat:#e3e8ee;}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0f1828;--panel:#16233a;--line:#24354f;--fg:#e8eef6;--muted:#95a6bd;--acc:#6fe0c8;--hi:#6fe0c8;--seat:#22344d;}}
:root[data-theme=dark]{--bg:#0f1828;--panel:#16233a;--line:#24354f;--fg:#e8eef6;--muted:#95a6bd;--acc:#6fe0c8;--hi:#6fe0c8;--seat:#22344d;}
body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0}
.wrap{max-width:1180px;margin:0 auto;padding:28px 16px 48px;display:grid;gap:24px}
h1{font-size:clamp(24px,4vw,36px);margin:0}.muted{color:var(--muted)}.num{font-variant-numeric:tabular-nums;font-family:ui-monospace,Menlo,monospace}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px;display:grid;gap:6px;min-width:0}
.top{display:flex;justify-content:space-between;align-items:baseline}.rank{font-weight:700;font-size:20px;color:var(--acc)}
.chip{font:600 12px ui-monospace,monospace;padding:1px 8px;border-radius:99px;background:var(--seat)}
.label{font:500 13px ui-monospace,monospace;overflow-wrap:anywhere}.stats{display:flex;gap:10px;flex-wrap:wrap;font-size:12px;color:var(--muted)}
svg{width:100%;height:auto;display:block}.screen{font-size:11px;fill:var(--muted)}
</style></head><body><div class="wrap">
<header><h1 id="t"></h1><p class="muted" id="st"></p></header>
<section class="panel"><b>Seat scores</b> <span class="muted">(darker = better, 0-100; <span id="src"></span>)</span><div id="heat" style="max-width:640px"></div></section>
<section class="panel muted" id="how"></section>
<section><h2 style="margin:0 0 10px">Top arrangements</h2><div class="grid" id="g"></div></section>
</div>
<script>
const D = /*__DATA__*/null;
const xs = D.seats.map(s=>s.x), ys = D.seats.map(s=>s.y);
const X0=Math.min(...xs), X1=Math.max(...xs), Y1=Math.max(...ys);
const SS=D.seats.map(s=>s.s), SMIN=Math.min(...SS), SMAX=Math.max(...SS)||1;
function map(hi, heat, scale){
  const W=(X1-X0+3)*scale, H=(Y1+3)*scale, set=new Set(hi||[]);
  let out=`<svg viewBox="0 0 ${W} ${H}" role="img"><text class="screen" x="${W/2}" y="${scale*0.8}" text-anchor="middle">SCREEN</text>`;
  for(const s of D.seats){
    const x=(s.x-X0+1)*scale, y=(s.y+1.6)*scale; let fill='var(--seat)', op=1;
    if(heat){fill='var(--acc)'; op=0.06+0.94*Math.pow((s.s-SMIN)/((SMAX-SMIN)||1),1.5);}
    if(set.has(s.k)){fill='var(--hi)'; op=1;}
    if(!s.u && !set.has(s.k)) op=heat?0.15:0.35;
    out+=`<rect x="${x}" y="${y}" width="${scale*0.82}" height="${scale*0.78}" rx="${scale*0.15}" fill="${fill}" opacity="${op.toFixed(2)}"><title>${s.k} ${s.s}</title></rect>`;
  }
  return out+'</svg>';
}
document.getElementById('t').textContent=D.title;
document.getElementById('st').textContent=(D.subtitle?D.subtitle+' · ':'')+'generated '+D.generated;
document.getElementById('src').textContent=D.source;
document.getElementById('heat').innerHTML=map([],true,14);
const P=D.prefs;
document.getElementById('how').textContent=`value = mean seat score − ${P.group_penalty}×(groups−1) − ${P.spread_weight}×max(0, spread−${P.min_spread}) − ${P.gap_weight}×trapped seats. Allowed group sizes ${P.sizes.join(', ')}; max singles ${P.max_singles}. Only arrangements the site lets you click are listed (pair rule).`;
document.getElementById('g').innerHTML=D.top.map(c=>`<div class="card"><div class="top"><span class="rank">#${c.rank}</span><span class="chip">${c.shape}</span></div>
<div class="label">${c.label}</div>${map(c.seats,false,9)}
<div class="stats"><span>value <span class="num">${c.value.toFixed(2)}</span></span><span>score <span class="num">${c.score.toFixed(2)}</span></span><span>spread <span class="num">${c.spread}</span></span><span>trapped <span class="num">${c.trapped}</span></span></div>
<div class="stats">clicks: <span class="num">${c.clicks.join(' ')}</span></div></div>`).join('');
</script></body></html>
"""


def render_html(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.replace("/*__DATA__*/null", payload).replace(
        "<title>Seat Ranking</title>", f"<title>{html.escape('Seat Ranking')}</title>")

import html
BG="#07090f"
Y="#FFD60A"; B="#2979FF"
def svg(candles, box, kind_color, side, highlight=(0,1)):
    W,H=340,250; pad_t,pad_b=22,26
    lo=min(c[2] for c in candles+[]) ; hi=max(c[1] for c in candles)
    lo=min(lo,box[1]); hi=max(hi,box[2])
    rng=hi-lo; lo-=rng*.06; hi+=rng*.06
    y=lambda p: pad_t+(hi-p)/(hi-lo)*(H-pad_t-pad_b)
    step=44; x0=40
    X=lambda i: x0+i*step
    out=[f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg">']
    for k in range(1,5):
        gy=pad_t+k*(H-pad_t-pad_b)/5
        out.append(f'<line x1="0" x2="{W}" y1="{gy:.1f}" y2="{gy:.1f}" stroke="#16203a" stroke-width="1"/>')
    bx,blo,bhi,bars=box
    left=X(bx)-step*0.4; width=step*(bars-0.2)
    out.append(f'<rect x="{left:.1f}" y="{y(bhi):.1f}" width="{width:.1f}" height="{y(blo)-y(bhi):.1f}" fill="{kind_color}" fill-opacity=".10" stroke="{kind_color}" stroke-width="1.6" rx="1"/>')
    ly = y(blo)+13 if side=="bear" else y(bhi)-5
    label=f'<text x="{left+width-2:.1f}" y="{ly:.1f}" text-anchor="end" fill="{kind_color}" font-size="10" font-weight="800" letter-spacing=".08em">EOB</text>'
    bw=13
    for i,(o,h,l,c) in enumerate(candles):
        up=c>=o; dim = i not in highlight
        op=".38" if dim else "1"
        stroke="#e8edf7" if up else "#aab3c7"
        fill="#f4f6fb" if up else "#4b5263"
        out.append(f'<g opacity="{op}"><line x1="{X(i)}" x2="{X(i)}" y1="{y(h):.1f}" y2="{y(l):.1f}" stroke="{stroke}" stroke-width="2.4"/>'
                   f'<rect x="{X(i)-bw}" y="{y(max(o,c)):.1f}" width="{2*bw}" height="{max(abs(y(o)-y(c)),1.5):.1f}" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/></g>')
    out.append(label)
    for i,t in zip(highlight,("C1","C2")):
        out.append(f'<text x="{X(i)}" y="{H-8}" text-anchor="middle" fill="#8593b3" font-size="10" font-weight="700" letter-spacing=".1em">{t}</text>')
    out.append(f'<text x="{X(bx)+step*(bars-1)/2:.1f}" y="{H-8}" text-anchor="middle" fill="{kind_color}" font-size="9" opacity=".8">◂ {bars} velas ▸</text>' if False else '')
    out.append('</svg>')
    return "".join(out)

cards=[
 ("01","Mecha · Bajista",Y,"bear",
  "C1 blanca. C2 negra que abre en o por encima de la apertura de C1 y cierra en o por debajo de su mínimo.",
  "El cuerpo de C2 envuelve <b>toda la mecha inferior</b> de C1.",
  "Recuadro amarillo sobre la mecha inferior de C1 (de su mínimo a su apertura), desde C1 y 5 velas a la derecha.",
  [(100,106,95,104.5),(104.5,104.8,92,92.5),(92.5,96.5,91,95.5),(95.5,99,93,94),(94,95,90,90.8)],(0,95,100,5)),
 ("02","Mecha · Alcista",Y,"bull",
  "C1 negra. C2 blanca que abre en o por debajo de la apertura de C1 y cierra en o por encima de su máximo.",
  "El cuerpo de C2 envuelve <b>toda la mecha superior</b> de C1.",
  "Recuadro amarillo sobre la mecha superior de C1 (de su apertura a su máximo), desde C1 y 5 velas a la derecha.",
  [(104.5,110,99,100),(100,112,99.8,111),(111,113,107,108),(108,111.5,106.5,111),(111,115,110,114.5)],(0,104.5,110,5)),
 ("03","Cuerpo · Bajista",B,"bear",
  "C2 negra cuyo máximo llega al techo del cuerpo de C1 y cuya apertura queda en o por debajo de su base.",
  "La mecha superior de C2 <b>cubre todo el cuerpo</b> de C1 <b>sin barrer su mínimo</b> (si lo barre, no vale: es señal alcista).",
  "Recuadro azul sobre la mecha superior de C2 (de su apertura a su máximo), desde C2 y 5 velas a la derecha.",
  [(104,108,98,101),(100.8,105,98.5,99),(99,100,96,96.5),(96.5,98,94.5,95),(95,95.5,92,92.5)],(1,100.8,105,5)),
 ("04","Cuerpo · Alcista",B,"bull",
  "C2 blanca cuyo mínimo llega a la base del cuerpo de C1 y cuya apertura queda en o por encima de su techo.",
  "La mecha inferior de C2 <b>cubre todo el cuerpo</b> de C1 <b>sin barrer su máximo</b> (si lo barre, no vale: es señal bajista).",
  "Recuadro azul sobre la mecha inferior de C2 (de su mínimo a su apertura), desde C2 y 5 velas a la derecha.",
  [(101,107,97,104),(104.2,106,100,105.5),(105.5,108.5,105,108),(108,110,107,109.5),(109.5,113,109,112.5)],(1,100,104.2,5)),
]
cards_html=""
for n,title,col,side,rule,key,mark,cs,box in cards:
    tag="Bajista" if side=="bear" else "Alcista"
    tagc="#f87171" if side=="bear" else "#34d399"
    cards_html+=f'''<div class="card" style="--k:{col}"><div class="n">{n}</div>
<span class="tag">EOB {title.split(' · ')[0]}</span> <span class="tag side" style="--s:{tagc}">{tag}</span>
<h3>{key}</h3>
<div class="chart">{svg(cs,(box[0],box[1],box[2],box[3]),col,side)}</div>
<ul><li><b>Regla</b>{rule}</li><li><b>Marca</b>{mark}</li></ul></div>'''
page=f'''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>EOB · Patrones</title>
<style>
:root{{--bg:{BG};--card:#0e1320;--line:#1f2a44;--tx:#e8edf7;--mut:#8593b3;--cy:#22d3ee}}
*{{box-sizing:border-box;margin:0}}
body{{background:radial-gradient(1200px 600px at 15% -10%,#12234a 0%,transparent 60%),radial-gradient(900px 500px at 100% 0%,#2b2a0e 0%,transparent 55%),var(--bg);color:var(--tx);font-family:"Segoe UI",Inter,system-ui,sans-serif;padding:40px 24px}}
.wrap{{max-width:1180px;margin:0 auto}}
.kick{{letter-spacing:.35em;font-size:12px;color:var(--cy);text-transform:uppercase;font-weight:700}}
h1{{font-size:clamp(44px,7vw,84px);line-height:.95;font-weight:900;margin:10px 0 14px;letter-spacing:-.03em;background:linear-gradient(95deg,#fff 10%,{Y} 50%,{B});-webkit-background-clip:text;background-clip:text;color:transparent}}
.sub{{color:var(--mut);max-width:780px;font-size:17px;line-height:1.5}}
.legend{{display:flex;gap:14px;flex-wrap:wrap;margin:26px 0 8px}}
.lg{{display:flex;align-items:center;gap:10px;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 16px;font-size:14px}}
.sw{{width:30px;height:18px;border-radius:3px;border:2px solid var(--c);background:color-mix(in srgb,var(--c) 10%,transparent)}}
.grid{{display:grid;grid-template-columns:repeat(2,1fr);gap:18px;margin-top:22px}}
.card{{position:relative;background:var(--card);border:1px solid var(--line);border-radius:22px;padding:22px 24px;overflow:hidden}}
.card:before{{content:"";position:absolute;inset:0 0 auto 0;height:5px;background:var(--k)}}
.card .n{{position:absolute;right:18px;top:6px;font-size:84px;font-weight:900;color:var(--k);opacity:.1;line-height:1}}
.tag{{display:inline-block;font-size:11px;font-weight:800;letter-spacing:.14em;text-transform:uppercase;color:var(--k);border:1px solid var(--k);border-radius:99px;padding:3px 10px}}
.tag.side{{color:var(--s);border-color:var(--s)}}
h3{{font-size:20px;font-weight:700;margin:12px 0 10px;line-height:1.3}} h3 b{{color:var(--k)}}
.chart{{background:#080c15;border:1px solid var(--line);border-radius:14px;padding:6px;margin-bottom:14px}}
.chart svg{{display:block;width:100%;height:auto}}
ul{{list-style:none;padding:0;display:grid;gap:8px}}
li{{display:grid;grid-template-columns:64px 1fr;gap:10px;font-size:14px;line-height:1.45;color:#cdd5e6}}
li b{{color:var(--k);font-size:11px;letter-spacing:.12em;text-transform:uppercase;padding-top:2px}}
.foot{{margin-top:26px;display:grid;grid-template-columns:repeat(4,1fr);gap:14px}}
.kpi{{background:linear-gradient(180deg,#121a2e,#0d1424);border:1px solid var(--line);border-radius:16px;padding:14px 18px}}
.kpi b{{display:block;font-size:26px;font-weight:900}} .kpi span{{font-size:11px;color:var(--mut);text-transform:uppercase;letter-spacing:.12em}}
@media (max-width:820px){{.grid,.foot{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">
<div class="kick">TradingBot · Botón EOB</div>
<h1>EOB · 4 patrones</h1>
<p class="sub">Dos patrones de dos velas (C1 y C2), cada uno con su lado alcista y bajista. Con el botón EOB encendido se marcan en las últimas velas descargadas del timeframe que estés viendo.</p>
<div class="legend">
<div class="lg"><div class="sw" style="--c:{Y}"></div><span><b>Amarillo</b> · el <b>cuerpo</b> de C2 envuelve una <b>mecha</b> de C1</span></div>
<div class="lg"><div class="sw" style="--c:{B}"></div><span><b>Azul</b> · una <b>mecha</b> de C2 cubre el <b>cuerpo</b> de C1</span></div>
</div>
<div class="grid">{cards_html}</div>
<div class="foot">
<div class="kpi"><span>Velas analizadas</span><b>1000</b></div>
<div class="kpi"><span>Largo del recuadro</span><b>5 velas</b></div>
<div class="kpi"><span>Relleno</span><b>10 %</b></div>
<div class="kpi"><span>Configurable</span><b>⚙ junto a EOB</b></div>
</div></div></body></html>'''
open("docs/infografia_eob.html","w").write(page)

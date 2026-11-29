BG="#07090f"; PANEL="#0d1320"; LINE="#1b2540"; TXT="#e8edf7"; MUT="#8d97ad"
G="#22c55e"; R="#ef4444"; Y="#FFD60A"; B="#2979FF"; V="#a78bfa"
def bar(label,val,base,color,ref='azar'):
    return f'''<div class="bar"><span>{label}</span><div class="track"><div class="fill" style="width:{val*100/0.6:.1f}%;background:{color}"></div>
<div class="base" style="left:{base*100/0.6:.1f}%"></div></div><b>{val:.0%}</b><i>{ref} {base:.0%}</i></div>'''
def scheme():
    W,H=520,330
    y=lambda p: 20+(1.30-p)*(H-40)/0.75
    s=[f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg">']
    s.append(f'<rect x="10" y="{y(1.235)}" width="330" height="{y(0.985)-y(1.235)}" fill="{R}" fill-opacity=".10"/>')
    s.append(f'<rect x="10" y="{y(0.82)}" width="330" height="{y(0.555)-y(0.82)}" fill="{G}" fill-opacity=".10"/>')
    s.append(f'<text x="16" y="{y(1.235)+14}" fill="{R}" font-size="11" font-weight="700">ZONA DEL MÁXIMO · apertura + 0,20…0,73 × rango medio</text>')
    s.append(f'<text x="16" y="{y(0.555)-6}" fill="{G}" font-size="11" font-weight="700">ZONA DEL MÍNIMO · apertura − 0,16…0,71 × rango medio</text>')
    lv=[(1.20,"Máx. sem. -3",MUT),(1.11,"NWOG -2 CE",V),(1.06,"PWH",TXT),(0.93,"NWOG techo",V),(0.88,"NWOG suelo",V),(0.70,"PWL",TXT),(0.62,"Mín. sem. -2",MUT)]
    for p,n,c in lv:
        dash='' if n in("PWH","PWL") else 'stroke-dasharray="3 4"'
        s.append(f'<line x1="10" x2="360" y1="{y(p)}" y2="{y(p)}" stroke="{c}" stroke-opacity=".7" {dash}/>')
        s.append(f'<text x="366" y="{y(p)+4}" fill="{c}" font-size="11">{n}</text>')
    # prev candle
    s.append(f'<line x1="90" x2="90" y1="{y(1.06)}" y2="{y(0.70)}" stroke="{MUT}" stroke-width="2.4"/><rect x="72" y="{y(1.0)}" width="36" height="{y(0.78)-y(1.0)}" fill="{MUT}" fill-opacity=".35" stroke="{MUT}"/>')
    s.append(f'<text x="90" y="{H-4}" fill="{MUT}" font-size="11" text-anchor="middle">Semana anterior</text>')
    # proposed
    s.append(f'<line x1="230" x2="230" y1="{y(1.11)}" y2="{y(0.88)}" stroke="{G}" stroke-width="3"/><rect x="206" y="{y(1.075)}" width="48" height="{y(0.93)-y(1.075)}" fill="{G}" stroke="{G}"/>')
    s.append(f'<circle cx="230" cy="{y(1.11)}" r="5" fill="{Y}"/><circle cx="230" cy="{y(0.88)}" r="5" fill="{Y}"/>')
    s.append(f'<text x="262" y="{y(1.11)-6}" fill="{Y}" font-size="11" font-weight="700">H · viernes · en NWOG -2 CE</text>')
    s.append(f'<text x="262" y="{y(0.88)+16}" fill="{Y}" font-size="11" font-weight="700">L · lunes · en NWOG suelo</text>')
    s.append(f'<text x="230" y="{H-4}" fill="{TXT}" font-size="11" font-weight="700" text-anchor="middle">Vela propuesta: «Rompe PWH»</text>')
    s.append('</svg>'); return "".join(s)
steps=[
 ("1","Perfil de la semana anterior","Rango frente a la media de 12 semanas (pequeño / normal / grande) × dónde cerró dentro de su rango (tercio bajo / medio / alto) = <b>9 perfiles</b>."),
 ("2","Relación CRT más probable","Para su perfil, qué hicieron las semanas históricas: interior, barre PWH/PWL y vuelve, rompe PWH/PWL o barre ambos. Da también la probabilidad de tomar cada lado."),
 ("3","Zonas desde la apertura del domingo","Máximo y mínimo = apertura ± los cuartiles 25–75 % de la excursión semanal. Cada zona contiene el extremo <b>la mitad</b> de las semanas."),
 ("4","Niveles dentro de la zona","Máximos y mínimos de las <b>4 semanas anteriores</b> y <b>NWOG</b> (techo, suelo y CE) de esta y de las 4 anteriores: el extremo se gira en ellos más que en niveles al azar."),
 ("5","Días y lente de Romeo (ep. 2)","Lunes-miércoles: manipulación (turtle soup de la consolidación) hacia un nivel clave emparejado con un viejo mínimo o máximo. Miércoles-viernes: la explosión, el <b>market maker model</b> del TF inferior (nivel semanal → D1, diario → H4). Si toma el PWH: mínimo el lunes (44 %) y máximo el viernes (44 %). Ojo: ese reparto de días también sale en un paseo aleatorio (87 % real, 90 % azar); la ventaja está en el nivel."),
 ("6","Contexto: vela -1 frente a vela -2","Criterio de las reglas de sesgo: ¿la vela -1 barrió el máximo o el mínimo de la -2 y cerró dentro, o cerró con cuerpo fuera? Se muestra con lo que hizo la semana siguiente, pero <b>no cambia la predicción</b>: en la validación la empeoró, porque ya lo recoge dónde cerró la vela -1."),
 ("7","Vela esquemática (OHLC)","Escenario más probable + extremos en la mediana de su zona, ajustados al nivel de referencia más cercano que respete el escenario + días → apertura, máximo, mínimo y cierre."),
]
cards="".join(f'<div class="st"><div class="n">{n}</div><div><h3>{t}</h3><p>{d}</p></div></div>' for n,t,d in steps)
bars="".join([bar("Relación CRT (6 opciones)",.36,.28,B,"base"),bar("Máximo dentro de su zona",.49,.50,R,"objetivo"),bar("Mínimo dentro de su zona",.50,.50,G,"objetivo"),
              bar("Día del máximo",.31,.20,Y),bar("Día del mínimo",.29,.20,Y)])
page=f'''<!doctype html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box}}body{{margin:0;background:{BG};color:{TXT};font-family:Inter,Segoe UI,Arial,sans-serif}}
.wrap{{width:1280px;padding:40px 48px}}.kick{{color:{B};font-size:13px;letter-spacing:.14em;text-transform:uppercase;font-weight:700}}
h1{{margin:6px 0 4px;font-size:38px}}.sub{{color:{MUT};font-size:15px;margin:0 0 26px;max-width:1100px;line-height:1.45}}
.row{{display:grid;grid-template-columns:1fr 560px;gap:28px}}.st{{display:flex;gap:14px;background:{PANEL};border:1px solid {LINE};border-radius:10px;padding:14px 16px;margin-bottom:10px}}
.n{{flex:0 0 32px;height:32px;border-radius:50%;background:{B};display:grid;place-items:center;font-weight:800}}
h3{{margin:2px 0 4px;font-size:16px}}p{{margin:0;color:{MUT};font-size:13.5px;line-height:1.45}}p b{{color:{TXT}}}
.box{{background:{PANEL};border:1px solid {LINE};border-radius:10px;padding:16px}}.box h4{{margin:0 0 10px;font-size:13px;color:{MUT};text-transform:uppercase;letter-spacing:.1em}}
.bar{{display:grid;grid-template-columns:190px 1fr 46px 70px;align-items:center;gap:10px;font-size:13px;margin:9px 0}}
.track{{position:relative;height:12px;background:#121a2c;border-radius:6px}}.fill{{height:100%;border-radius:6px}}
.base{{position:absolute;top:-4px;width:2px;height:20px;background:{TXT};opacity:.7}}.bar i{{color:{MUT};font-style:normal;font-size:12px}}
.no{{margin-top:14px;border-left:3px solid {R};padding:10px 14px;background:#1a0f14;border-radius:6px;font-size:13.5px;color:{MUT};line-height:1.5}}.no b{{color:{TXT}}}
.foot{{display:flex;gap:14px;margin-top:20px}}.kpi{{flex:1;background:{PANEL};border:1px solid {LINE};border-radius:10px;padding:12px 16px}}
.kpi span{{display:block;color:{MUT};font-size:12px}}.kpi b{{font-size:22px}}
</style></head><body><div class="wrap">
<div class="kick">TradingBot · Bias · Predicción del domingo</div>
<h1>Cómo se anticipa el OHLC de la vela semanal</h1>
<p class="sub">Se calcula una vez al abrir el mercado el domingo (17:00 NY) y vale toda la semana. Todo sale de 9.063 velas semanales de EURUSD, GBPUSD, NAS100, DJ30, SP500, XAUUSD y XAGUSD (2000-2026), y cada cifra se validó <b>walk-forward</b>: cada año se predijo solo con los años anteriores.</p>
<div class="row"><div>{cards}</div>
<div><div class="box"><h4>Esquema de la vela propuesta</h4>{scheme()}</div>
<div class="box" style="margin-top:14px"><h4>Aciertos fuera de muestra (2010-2026) · la raya blanca es la referencia</h4>{bars}</div>
<div class="no"><b>Lo que no se puede predecir</b> con las velas anteriores: la dirección (el 55 % de las semanas son alcistas; ningún modelo lo mejora y la regla de sesgo vela -1/-2 aplicada a semanas acierta solo el 51 %), el tipo de vela y qué extremo se forma primero. La vela es un <b>escenario</b>, no una señal de entrada.</div>
</div></div>
<div class="foot">
<div class="kpi"><span>Grado de acierto 2024-2026</span><b>45 %</b> <span>frente a 41 % de una predicción ingenua</span></div>
<div class="kpi"><span>Extremo girado en NWOG</span><b>55-60 %</b> <span>frente a 44 % al azar</span></div>
<div class="kpi"><span>Extremo girado en máx./mín. de 4 semanas</span><b>50-52 %</b> <span>frente a 44-46 % al azar</span></div>
<div class="kpi"><span>Comprobación 2024-2026 (velas 1 h)</span><b>CRT 35 % · zonas 48-50 %</b></div>
</div></div></body></html>'''
open("docs/infografia_prediccion_semanal.html","w").write(page)

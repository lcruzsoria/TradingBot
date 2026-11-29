"""Revisión semanal (CRTology ep.1, "SS"): para cada semana, cuándo se hicieron el máximo y el mínimo (día y hora de NY),
qué forma tuvo la vela semanal (con las velas de 1 h) y qué nivel clave de la semana anterior lanzó la reversión.
Genera un Excel con las hojas Semanas, Días, Resumen y Metodología.

Uso (desde la raíz del proyecto):
    # con velas de PU Prime (hora del servidor, NY + 7 h), descargadas antes con descargar_velas.py:
    uv run --with pyarrow python scripts/descargar_velas.py --tf 1h --simbolos EURUSD --perfil puprime
    uv run --with pyarrow --with openpyxl python scripts/revision_semanal.py --parquet analisis/1h/puprime/EURUSD.parquet --simbolo EURUSD
    # con las velas de Yahoo guardadas en velas/<ACTIVO>/h1_yahoo.csv (UTC), uno o todos los activos:
    uv run --with openpyxl python scripts/revision_semanal.py --simbolo EURUSD
    uv run --with openpyxl python scripts/revision_semanal.py --todos
Los Excel se guardan en velas/<ACTIVO>/revision_semanal_<ACTIVO>.xlsx.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
DIAS_SEMANA = ["Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes"]
SESIONES = [(18, 24, "Asia (18-24)"), (0, 6, "Londres (00-06)"), (6, 12, "NY AM (06-12)"), (12, 18, "NY PM (12-18)")]
TIPOS = ["Alcista llena", "Alcista: baja y luego sube", "Pin bar alcista", "Bajista llena", "Bajista: sube y luego baja",
         "Pin bar bajista", "Indecisión (doji)"]
CRT = ["Interior", "Barre máximo y cierra dentro", "Barre mínimo y cierra dentro", "Rompe y cierra arriba",
       "Rompe y cierra abajo", "Exterior (barre ambos)"]
VELAS = Path(__file__).resolve().parents[1] / "velas"
# activo -> (ticker de Yahoo, tamaño del pip/punto, unidad, decimales del precio)
ASSETS = {
    "EURUSD": ("EURUSD=X", 0.0001, "pips", 5), "GBPUSD": ("GBPUSD=X", 0.0001, "pips", 5),
    "NAS100": ("NQ=F", 1.0, "puntos", 2), "DJ30": ("YM=F", 1.0, "puntos", 0), "SP500": ("ES=F", 1.0, "puntos", 2),
    "XAUUSD": ("GC=F", 1.0, "$", 2), "XAGUSD": ("SI=F", 0.01, "centavos", 3),
}
SERVER_MINUS_NY_H = 7            # PU Prime / MT5: el servidor va 7 h por delante de Nueva York todo el año

# Umbrales (también en la hoja Metodología)
PIN_BODY = 0.30                  # cuerpo < 30 % del rango -> pin bar o indecisión
PIN_WICK = 0.55                  # mecha dominante de un pin bar >= 55 % del rango
LLENA_WICK = 0.25                # mecha contraria < 25 % del rango -> vela llena
TOQUE_MIN_PIPS = 3.0             # tolerancia de "toque" sin atravesar: max(3 pips, 5 % del rango semanal anterior)
TOQUE_PCT = 0.05
BARRIDO_PCT = 0.20               # un barrido puede atravesar el nivel hasta el 20 % del rango semanal anterior
RECLAIM_BARS = 12                # ... y tiene que volver a cerrar al otro lado en las 12 velas de 1 h siguientes


def pips(x: float, pip: float) -> float:
    return round(x / pip, 1)


def sesion(hour: int) -> str:
    return next(name for a, b, name in SESIONES if a <= hour < b)


def load(parquet: str | None, csv: str | None) -> pd.DataFrame:
    if parquet:
        df = pd.read_parquet(parquet)
        ts = df["ts"].astype("int64") if "ts" in df else pd.to_datetime(df["time"]).astype("int64") // 10**9
        ny = pd.to_datetime(ts - SERVER_MINUS_NY_H * 3600, unit="s")             # hora del servidor -> hora de NY
    else:
        df = pd.read_csv(csv)
        ny = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("America/New_York").dt.tz_localize(None)
    out = pd.DataFrame({"ny": ny.values, "open": df["open"].values, "high": df["high"].values, "low": df["low"].values,
                        "close": df["close"].values})
    out = out.sort_values("ny").drop_duplicates("ny").reset_index(drop=True)
    out["tday"] = (out["ny"] + pd.Timedelta(hours=7)).dt.normalize()            # día de trading: de 17:00 a 17:00 NY
    out = out[out["tday"].dt.dayofweek < 5].reset_index(drop=True)              # fuera las velas sueltas del fin de semana
    out["week"] = out["tday"] - pd.to_timedelta(out["tday"].dt.dayofweek, unit="D")   # lunes de la semana
    return out


@dataclass
class Level:
    name: str
    price: float


def prev_levels(prev: pd.DataFrame, week_open: float) -> list[Level]:
    """Niveles de la semana anterior (y la apertura de esta), sin repetir precio: manda el de más rango."""
    hi, lo = prev["high"].max(), prev["low"].min()
    levels = [Level("PWH (máximo sem. anterior)", hi), Level("PWL (mínimo sem. anterior)", lo),
              Level("EQ 50 % sem. anterior", (hi + lo) / 2), Level("Apertura sem. anterior", prev["open"].iloc[0]),
              Level("Cierre sem. anterior", prev["close"].iloc[-1]), Level("Apertura de la semana", week_open)]
    for day, g in prev.groupby("tday"):
        name = DIAS[day.dayofweek].lower()
        levels += [Level(f"Máximo del {name} anterior", g["high"].max()), Level(f"Mínimo del {name} anterior", g["low"].min())]
    seen, out = set(), []
    for lv in levels:
        key = round(lv.price, 5)
        if key not in seen:
            seen.add(key)
            out.append(lv)
    return out


def key_level(cur: pd.DataFrame, idx: int, side: str, levels: list[Level], prev_range: float, pip: float) -> dict:
    """Nivel clave del extremo `side` ("low"/"high") de la semana: barrido (turtle soup) o toque sin atravesar."""
    x = cur.loc[idx, side]
    tol = max(TOQUE_MIN_PIPS * pip, TOQUE_PCT * prev_range)
    sweep = BARRIDO_PCT * prev_range
    after = cur.loc[idx: idx + RECLAIM_BARS, "close"]
    best = None
    for lv in levels:
        d = x - lv.price if side == "low" else lv.price - x           # > 0: no llegó; < 0: lo atravesó
        if 0 <= d <= tol:
            kind = "Toque"
        elif -sweep <= d < 0 and ((after > lv.price).any() if side == "low" else (after < lv.price).any()):
            kind = "Barrido"
        else:
            continue
        if best is None or abs(d) < abs(best[1]):
            best = (lv, d, kind)
    if best is None:
        near = min(levels, key=lambda lv: abs(x - lv.price))
        return {"nivel": "Sin nivel claro", "precio": near.price, "dist": pips(abs(x - near.price), pip),
                "tipo": f"Más cercano: {near.name}"}
    lv, d, kind = best
    return {"nivel": lv.name, "precio": lv.price, "dist": pips(abs(d), pip), "tipo": kind}


def candle_type(o: float, h: float, l: float, c: float) -> str:
    r = h - l
    if r <= 0:
        return "Indecisión (doji)"
    body, up, lo = abs(c - o) / r, (h - max(o, c)) / r, (min(o, c) - l) / r
    if body < PIN_BODY:
        if lo >= PIN_WICK:
            return "Pin bar alcista"
        if up >= PIN_WICK:
            return "Pin bar bajista"
        return "Indecisión (doji)"
    if c > o:
        return "Alcista: baja y luego sube" if lo >= LLENA_WICK else "Alcista llena"
    return "Bajista: sube y luego baja" if up >= LLENA_WICK else "Bajista llena"


def crt_relation(h, l, c, ph, pl) -> str:
    up, down = h > ph, l < pl
    if up and down:
        return "Exterior (barre ambos)"
    if up:
        return "Rompe y cierra arriba" if c > ph else "Barre máximo y cierra dentro"
    if down:
        return "Rompe y cierra abajo" if c < pl else "Barre mínimo y cierra dentro"
    return "Interior"


def analyse(df: pd.DataFrame, pip: float, min_bars: int = 60) -> tuple[pd.DataFrame, pd.DataFrame]:
    weeks = [g.reset_index(drop=True) for _, g in df.groupby("week") if len(g) >= min_bars]
    rows, days = [], []
    for k, cur in enumerate(weeks):
        o, h, l, c = cur["open"].iloc[0], cur["high"].max(), cur["low"].min(), cur["close"].iloc[-1]
        ih, il = int(cur["high"].idxmax()), int(cur["low"].idxmin())
        th, tl = cur.loc[ih, "ny"], cur.loc[il, "ny"]
        tipo = candle_type(o, h, l, c)
        first_low = il < ih or (il == ih and c > o)
        row = {
            "Semana (lunes)": cur["week"].iloc[0].date(), "Apertura": o, "Máximo": h, "Mínimo": l, "Cierre": c,
            "Rango (pips)": pips(h - l, pip), "Cuerpo (pips)": pips(c - o, pip),
            "Día del máximo": DIAS[th.dayofweek], "Fecha y hora del máximo (NY)": th.to_pydatetime(), "Sesión del máximo": sesion(th.hour),
            "Día del mínimo": DIAS[tl.dayofweek], "Fecha y hora del mínimo (NY)": tl.to_pydatetime(), "Sesión del mínimo": sesion(tl.hour),
            "Primero se hizo": "Mínimo" if first_low else "Máximo",
            "Horas entre extremos": round(abs((th - tl).total_seconds()) / 3600),
            "Secuencia": "O → L → H → C" if first_low else "O → H → L → C",
            "Tipo de vela semanal": tipo,
            "Mecha superior %": (h - max(o, c)) / (h - l), "Cuerpo %": abs(c - o) / (h - l),
            "Mecha inferior %": (min(o, c) - l) / (h - l),
        }
        if k > 0:
            prev = weeks[k - 1]
            ph, pl = prev["high"].max(), prev["low"].min()
            levels = prev_levels(prev, o)
            launch_side, other_side = ("low", "high") if first_low else ("high", "low")
            launch = key_level(cur, il if first_low else ih, launch_side, levels, ph - pl, pip)
            other = key_level(cur, ih if first_low else il, other_side, levels, ph - pl, pip)
            row |= {
                "Tipo de vela sem. anterior": rows[-1]["Tipo de vela semanal"],
                "Relación con sem. anterior (CRT)": crt_relation(h, l, c, ph, pl),
                "Extremo de reversión": "Mínimo de la semana" if first_low else "Máximo de la semana",
                "Nivel clave de la reversión": launch["nivel"], "Interacción": launch["tipo"],
                "Precio del nivel": launch["precio"], "Distancia al nivel (pips)": launch["dist"],
                "Nivel en el otro extremo": other["nivel"], "Interacción otro extremo": other["tipo"],
                "Precio nivel otro extremo": other["precio"],
            }
        rows.append(row)
        for day, g in cur.groupby("tday"):
            g = g.reset_index(drop=True)
            jh, jl = int(g["high"].idxmax()), int(g["low"].idxmin())
            do, dh, dl, dc = g["open"].iloc[0], g["high"].max(), g["low"].min(), g["close"].iloc[-1]
            days.append({
                "Semana (lunes)": cur["week"].iloc[0].date(), "Día de trading": day.date(), "Día": DIAS[day.dayofweek],
                "Apertura": do, "Máximo": dh, "Mínimo": dl, "Cierre": dc, "Rango (pips)": pips(dh - dl, pip),
                "Dirección": "Alcista" if dc > do else "Bajista" if dc < do else "Plana",
                "Hora del máximo (NY)": g.loc[jh, "ny"].to_pydatetime(), "Sesión del máximo": sesion(g.loc[jh, "ny"].hour),
                "Hora del mínimo (NY)": g.loc[jl, "ny"].to_pydatetime(), "Sesión del mínimo": sesion(g.loc[jl, "ny"].hour),
                "Primero se hizo": "Mínimo" if jl < jh else "Máximo",
                "Máximo de la semana": "Sí" if dh == row["Máximo"] else "", "Mínimo de la semana": "Sí" if dl == row["Mínimo"] else "",
                "Tipo de vela diaria": candle_type(do, dh, dl, dc),
            })
    sem = pd.DataFrame(rows)
    sem["Errores de ejecución"] = ""
    sem["Notas"] = ""
    return sem.iloc[::-1].reset_index(drop=True), pd.DataFrame(days).iloc[::-1].reset_index(drop=True)


# -- Excel ---------------------------------------------------------------------------------------------------------------
FONT = "Arial"
HEAD_FILL = PatternFill("solid", start_color="1F2A44")
INPUT_FILL = PatternFill("solid", start_color="FFF2CC")
THIN = Side(style="thin", color="D0D5DD")
BORDER = Border(bottom=THIN)


def write_table(ws, df: pd.DataFrame, formats: dict[str, str], widths: dict[str, int], inputs=()) -> None:
    for j, col in enumerate(df.columns, 1):
        cell = ws.cell(row=1, column=j, value=col)
        cell.font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        ws.column_dimensions[get_column_letter(j)].width = widths.get(col, 14)
    for i, rec in enumerate(df.itertuples(index=False), 2):
        for j, (col, v) in enumerate(zip(df.columns, rec), 1):
            if isinstance(v, float) and np.isnan(v):
                v = None
            cell = ws.cell(row=i, column=j, value=v)
            cell.font = Font(name=FONT, size=10)
            cell.border = BORDER
            if col in formats:
                cell.number_format = formats[col]
            if col in inputs:
                cell.fill = INPUT_FILL
    ws.row_dimensions[1].height = 42
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions


def build_excel(sem: pd.DataFrame, dias: pd.DataFrame, path: Path, symbol: str, source: str, pip: float,
                unit: str = "pips", decimals: int = 5, next_week: str | None = None) -> None:
    sem = sem.rename(columns=lambda c: c.replace("(pips)", f"({unit})"))
    dias = dias.rename(columns=lambda c: c.replace("(pips)", f"({unit})"))
    wb = Workbook()
    ws = wb.active
    ws.title = "Semanas"
    price = "0" + ("." + "0" * decimals if decimals else "")
    fmt = {c: price for c in ("Apertura", "Máximo", "Mínimo", "Cierre", "Precio del nivel", "Precio nivel otro extremo")}
    fmt |= {"Semana (lunes)": "dd/mm/yyyy", "Fecha y hora del máximo (NY)": "ddd dd/mm/yyyy hh:mm",
            "Fecha y hora del mínimo (NY)": "ddd dd/mm/yyyy hh:mm", "Mecha superior %": "0%", "Cuerpo %": "0%",
            "Mecha inferior %": "0%", f"Rango ({unit})": "0.0", f"Cuerpo ({unit})": "0.0;-0.0", f"Distancia al nivel ({unit})": "0.0"}
    fmt[GRADE] = "0%"
    widths = {PRED: 70, LENS: 60, GRADE: 10, "Valoración": 10, "¿Lado previsto?": 10, "¿Patrón de la lente?": 10, "¿Acertó la relación CRT?": 12, "¿Máximo en su zona?": 11, "¿Mínimo en su zona?": 11,
              "¿Día del máximo?": 10, "¿Día del mínimo?": 10, "Fecha y hora del máximo (NY)": 22, "Fecha y hora del mínimo (NY)": 22, "Tipo de vela semanal": 24,
              "Tipo de vela sem. anterior": 24, "Relación con sem. anterior (CRT)": 26, "Nivel clave de la reversión": 28,
              "Nivel en el otro extremo": 28, "Interacción otro extremo": 26, "Errores de ejecución": 34, "Notas": 40,
              "Extremo de reversión": 20, "Sesión del máximo": 15, "Sesión del mínimo": 15, "Secuencia": 15}
    write_table(ws, sem, fmt, widths, inputs=("Errores de ejecución", "Notas"))
    ws.cell(row=1, column=list(sem.columns).index("Errores de ejecución") + 1).comment = Comment(
        "Para rellenar a mano cada sábado: errores de ejecución de la semana (Romeo, CRTology ep.1).", "TradingBot")
    tcol = get_column_letter(list(sem.columns).index("Tipo de vela semanal") + 1)
    last = ws.max_row
    for text, color in (("Alcista", "E6F4EA"), ("Bajista", "FDE8E8")):
        ws.conditional_formatting.add(f"{tcol}2:{tcol}{last}", CellIsRule(operator="beginsWith", formula=[f'"{text}"'],
                                                                         fill=PatternFill("solid", start_color=color)))

    wd = wb.create_sheet("Días")
    fmt_d = {c: price for c in ("Apertura", "Máximo", "Mínimo", "Cierre")}
    fmt_d |= {"Semana (lunes)": "dd/mm/yyyy", "Día de trading": "dd/mm/yyyy", "Hora del máximo (NY)": "ddd dd/mm hh:mm",
              "Hora del mínimo (NY)": "ddd dd/mm hh:mm", f"Rango ({unit})": "0.0"}
    write_table(wd, dias, fmt_d, {"Hora del máximo (NY)": 18, "Hora del mínimo (NY)": 18, "Tipo de vela diaria": 24,
                                  "Sesión del máximo": 15, "Sesión del mínimo": 15})

    rs = wb.create_sheet("Resumen", 0)
    rs.column_dimensions["A"].width = 34
    for col in "BCDEFG":
        rs.column_dimensions[col].width = 14
    rs["A1"] = f"Revisión semanal {symbol} · CRTology ep.1 (SS)"
    rs["A1"].font = Font(name=FONT, bold=True, size=14)
    rs["A2"] = (f"{len(sem)} semanas, del {sem['Semana (lunes)'].min():%d/%m/%Y} al {sem['Semana (lunes)'].max():%d/%m/%Y} · "
                f"velas de 1 h de {source} · horas de Nueva York")
    rs["A2"].font = Font(name=FONT, italic=True, size=10, color="555555")
    if next_week:
        rs["A3"] = next_week
        rs["A3"].font = Font(name=FONT, bold=True, size=10, color="1F2A44")
    n = len(sem) + 1
    cols = {c: get_column_letter(i + 1) for i, c in enumerate(sem.columns)}

    def rng(col: str) -> str:
        return f"Semanas!${cols[col]}$2:${cols[col]}${n}"

    row = 5

    def block(title: str, header: list[str], items: list[str], formulas) -> int:
        nonlocal row
        rs.cell(row=row, column=1, value=title).font = Font(name=FONT, bold=True, size=11, color="1F2A44")
        row += 1
        for j, hname in enumerate(header, 1):
            c = rs.cell(row=row, column=j, value=hname)
            c.font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
            c.fill = HEAD_FILL
            c.alignment = Alignment(horizontal="center", wrap_text=True)
        start = row + 1
        for item in items:
            row += 1
            rs.cell(row=row, column=1, value=item).font = Font(name=FONT, size=10)
            for j, (f, nf) in enumerate(formulas(row), 2):
                c = rs.cell(row=row, column=j, value=f)
                c.font = Font(name=FONT, size=10)
                c.number_format = nf
        row += 2
        return start

    top = block("¿Qué día se hace el máximo y el mínimo de la semana?", ["Día", "Máximo", "% máx.", "Mínimo", "% mín."],
                DIAS_SEMANA, lambda r: [(f'=COUNTIF({rng("Día del máximo")},$A{r})', "0"), (f"=B{r}/COUNTA({rng('Día del máximo')})", "0%"),
                                        (f'=COUNTIF({rng("Día del mínimo")},$A{r})', "0"), (f"=D{r}/COUNTA({rng('Día del mínimo')})", "0%")])
    chart = BarChart()
    chart.type = "col"
    chart.title = "Día del máximo y del mínimo semanal"
    chart.y_axis.title = "Semanas"
    chart.add_data(Reference(rs, min_col=2, min_row=top - 1, max_row=top + len(DIAS_SEMANA) - 1), titles_from_data=True)
    chart.add_data(Reference(rs, min_col=4, min_row=top - 1, max_row=top + len(DIAS_SEMANA) - 1), titles_from_data=True)
    chart.set_categories(Reference(rs, min_col=1, min_row=top, max_row=top + len(DIAS_SEMANA) - 1))
    chart.roundedCorners = False
    chart.legend.overlay = False
    chart.title.overlay = False
    chart.x_axis.delete = False
    chart.y_axis.delete = False
    chart.height, chart.width = 7.5, 15
    rs.add_chart(chart, "H4")

    block("¿En qué sesión (bloques de 6 h desde las 18:00 NY)?", ["Sesión", "Máximo", "% máx.", "Mínimo", "% mín."],
          [s[2] for s in SESIONES], lambda r: [(f'=COUNTIF({rng("Sesión del máximo")},$A{r})', "0"), (f"=B{r}/COUNTA({rng('Sesión del máximo')})", "0%"),
                                               (f'=COUNTIF({rng("Sesión del mínimo")},$A{r})', "0"), (f"=D{r}/COUNTA({rng('Sesión del mínimo')})", "0%")])
    block("Tipo de vela semanal", ["Tipo", "Semanas", "%"], TIPOS,
          lambda r: [(f'=COUNTIF({rng("Tipo de vela semanal")},$A{r})', "0"), (f"=B{r}/COUNTA({rng('Tipo de vela semanal')})", "0%")])
    block("Relación con la semana anterior (CRT)", ["Relación", "Semanas", "%"], CRT,
          lambda r: [(f'=COUNTIF({rng("Relación con sem. anterior (CRT)")},$A{r})', "0"),
                     (f"=B{r}/COUNTA({rng('Relación con sem. anterior (CRT)')})", "0%")])
    if PRED in cols:
        block("Predicción del domingo: aciertos (la tabla se ajustó con todo el histórico)", ["Comprobación", "Sí", "%"],
              list(WEIGHTS),
              lambda r: [(f'=COUNTIF(INDIRECT("Semanas!"&ADDRESS(2,MATCH($A{r},Semanas!$1:$1,0))&":"&ADDRESS({n},MATCH($A{r},Semanas!$1:$1,0))),"Sí")', "0"),
                         (f'=B{r}/COUNTIF(INDIRECT("Semanas!"&ADDRESS(2,MATCH($A{r},Semanas!$1:$1,0))&":"&ADDRESS({n},MATCH($A{r},Semanas!$1:$1,0))),"?*")', "0%")])
    if GRADE in cols:
        block("Grado de acierto de la predicción (pesos: lado 20, CRT 15, zonas 15 + 15, días 10 + 10, lente 15)",
              ["Medida", "Valor", ""], ["Grado medio", "Referencia: predicción ingenua", "Semanas con valoración alta (≥ 70 %)", "Semanas con valoración media",
                                        "Semanas con valoración baja (< 40 %)"],
              lambda r: [(f"=AVERAGE({rng(GRADE)})", "0%"), ("", "@")] if rs.cell(row=r, column=1).value == "Grado medio" else
              [(round(sum(NAIVE) / len(NAIVE), 4) if NAIVE else "", "0%"),
               ("siempre «rompe PWH», alcista, máx. viernes, mín. lunes, mismas zonas", "@")]
              if rs.cell(row=r, column=1).value.startswith("Referencia") else
              [(f'=COUNTIF({rng("Valoración")},"{ {"Semanas con valoración alta (≥ 70 %)": "Alta", "Semanas con valoración media": "Media"}.get(rs.cell(row=r, column=1).value, "Baja") }")', "0"),
               (f'=B{r}/COUNTA({rng("Valoración")})', "0%")])
    names = sem["Nivel clave de la reversión"].dropna().value_counts().index.tolist()
    block("Nivel clave que lanzó la reversión (extremo que se hizo primero)", ["Nivel", "Semanas", "%", "Barrido", "Toque"], names,
          lambda r: [(f'=COUNTIF({rng("Nivel clave de la reversión")},$A{r})', "0"),
                     (f"=B{r}/COUNTA({rng('Nivel clave de la reversión')})", "0%"),
                     (f'=COUNTIFS({rng("Nivel clave de la reversión")},$A{r},{rng("Interacción")},"Barrido")', "0"),
                     (f'=COUNTIFS({rng("Nivel clave de la reversión")},$A{r},{rng("Interacción")},"Toque")', "0")])
    rs.cell(row=row, column=1, value="Tipo de vela: semana anterior (filas) → esta semana (columnas)").font = Font(name=FONT, bold=True, size=11, color="1F2A44")
    row += 1
    short = ["Alc. llena", "Alc. baja-sube", "Pin alc.", "Baj. llena", "Baj. sube-baja", "Pin baj.", "Doji"]
    for j, s in enumerate(short, 2):
        c = rs.cell(row=row, column=j, value=s)
        c.font = Font(name=FONT, bold=True, color="FFFFFF", size=9)
        c.fill = HEAD_FILL
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    hdr = row
    for i, t in enumerate(TIPOS):
        row += 1
        rs.cell(row=row, column=1, value=t).font = Font(name=FONT, size=10)
        for j, t2 in enumerate(TIPOS, 2):
            c = rs.cell(row=row, column=j, value=f'=COUNTIFS({rng("Tipo de vela sem. anterior")},$A{row},{rng("Tipo de vela semanal")},"{t2}")')
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(horizontal="center")
    rs.cell(row=hdr + 1 + len(TIPOS), column=1,
            value="Cuenta de semanas; lee cada fila para ver qué vela suele seguir a cada tipo.").font = Font(name=FONT, italic=True, size=9, color="555555")
    for col in "BCDEFGH":
        rs.column_dimensions[col].width = 13

    mt = wb.create_sheet("Metodología")
    mt.column_dimensions["A"].width = 30
    mt.column_dimensions["B"].width = 110
    notes = [
        ("Origen", "CRTology ep.1 «SS» (Romeo): cada sábado, revisar la semana anterior y anotar cuándo (día y hora) se "
                   "hicieron el máximo y el mínimo, la forma de la vela semanal y el nivel clave semanal o diario que "
                   "lanzó la semana. Las columnas «Errores de ejecución» y «Notas» (amarillas) son para rellenarlas a mano."),
        ("Datos", f"{symbol}, velas de 1 hora de {source}. Los precios pueden diferir algo de los de tu broker; en índices, "
                  "oro y plata, Yahoo da el futuro continuo (NQ, YM, ES, GC, SI), con saltos en cada cambio de vencimiento "
                  f"y su propio horario (cierra de 17:00 a 18:00 NY). Distancias y rangos en {unit} (1 = {pip:g})."),
        ("Horario", "Todas las horas en Nueva York. Cada hora es la de apertura de la vela de 1 h en la que se hizo el extremo "
                    "(precisión de 1 h). Día de trading de 17:00 a 17:00 NY; la semana va del domingo 17:00 al viernes 17:00, "
                    "y se nombra por su lunes. Un extremo el domingo por la tarde sale como «Domingo»."),
        ("Sesiones", "Bloques de 6 h desde las 18:00 NY: Asia 18-24, Londres 00-06, NY AM 06-12 y NY PM 12-18."),
        ("Tipo de vela", f"Con apertura, máximo, mínimo y cierre semanales. Cuerpo < {PIN_BODY:.0%} del rango: pin bar si una "
                         f"mecha ≥ {PIN_WICK:.0%} del rango (alcista si es la inferior, bajista si es la superior); si no, "
                         f"indecisión (doji). Con más cuerpo: vela llena si la mecha contraria < {LLENA_WICK:.0%} del rango; "
                         "si no, «baja y luego sube» (alcista) o «sube y luego baja» (bajista). El orden de los extremos sale "
                         "de las velas de 1 h (columnas «Primero se hizo» y «Secuencia»). En los 13 primeros minutos del "
                         "vídeo Romeo habla de seis formas sin enumerarlas todas: esta clasificación es una aproximación "
                         "y se puede ajustar cuando las detalle; la séptima (doji) recoge las que no encajan."),
        ("Extremo de reversión", "El extremo de la semana que se hizo primero (en una semana que sube, el mínimo): es la "
                                 "«plataforma de lanzamiento» de la que habla Romeo. El otro extremo se analiza igual en "
                                 "las columnas «otro extremo»."),
        ("Niveles candidatos", "De la semana anterior: PWH, PWL, su 50 % (EQ), su apertura y su cierre, y el máximo y el "
                               "mínimo de cada uno de sus días; además, la apertura de la semana (con el cierre anterior "
                               "forman el NWOG)."),
        ("Interacción", f"Toque: el extremo se queda a menos de max({TOQUE_MIN_PIPS:g} {unit}, {TOQUE_PCT:.0%} del rango semanal "
                        f"anterior) del nivel sin atravesarlo. Barrido (turtle soup): lo atraviesa como mucho el "
                        f"{BARRIDO_PCT:.0%} del rango semanal anterior y vuelve a cerrar al otro lado en las {RECLAIM_BARS} "
                        "velas de 1 h siguientes. Si hay varios, el más cercano. «Sin nivel claro» si no hay ninguno: se "
                        "indica el más cercano y la distancia."),
        ("Relación CRT", "Rango de la semana frente al de la anterior: interior, barre el máximo o el mínimo y cierra "
                         "dentro (CRT), rompe y cierra fuera, o exterior (barre ambos)."),
        ("Pendiente", "Romeo aún no ha definido qué es para él un «key level» (lo deja para otro episodio). Cuando lo "
                      "haga, se ajustan los niveles candidatos. Con las velas de PU Prime: ver el uso en "
                      "scripts/revision_semanal.py."),
    ]
    for i, (k, v) in enumerate(notes, 1):
        a, b = mt.cell(row=i, column=1, value=k), mt.cell(row=i, column=2, value=v)
        a.font = Font(name=FONT, bold=True, size=10)
        b.font = Font(name=FONT, size=10)
        b.alignment = Alignment(wrap_text=True, vertical="top")
        a.alignment = Alignment(vertical="top")
    wb.save(path)


PRED = "Predicción del domingo (Claude)"
NAIVE: list[float] = []                # grado de la predicción ingenua de cada semana (referencia del Resumen)
LENS = "Lente de Romeo (esperado)"
GRADE = "Grado de acierto"
WEIGHTS = {"¿Lado previsto?": 20, "¿Acertó la relación CRT?": 15, "¿Máximo en su zona?": 15, "¿Mínimo en su zona?": 15,
           "¿Día del máximo?": 10, "¿Día del mínimo?": 10, "¿Patrón de la lente?": 15}
DIA_IDX = {"Domingo": 0, "Lunes": 0, "Martes": 1, "Miércoles": 2, "Jueves": 3, "Viernes": 4}


def add_predictions(sem: pd.DataFrame, symbol: str, decimals: int) -> str | None:
    """Añade a `sem` la predicción que el bot habría mostrado el domingo de cada semana (relación CRT, zonas con sus
    niveles de 4 semanas y NWOG, días y vela esquemática) y si acertó. Devuelve la de la semana que empieza."""
    d1 = VELAS / symbol / "d1_yahoo.csv"
    if not d1.exists():
        return None
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from prediccion_vela_semanal import weekly
    from tradingbot.skills.bias.semanal import CRT_NAMES, SIDE_OF, predict, trading_monday

    NAIVE.clear()
    w = weekly(symbol)
    fmt = (lambda x: f"{x:.{decimals}f}")
    yes = lambda b: "Sí" if b else "No"                              # noqa: E731
    rows = []
    for _, r in sem.iterrows():
        monday = pd.Timestamp(r["Semana (lunes)"])
        prev = w[w["week"] < monday]
        fc = predict(prev["open"], prev["high"], prev["low"], prev["close"], monday.date(), r["Apertura"])
        if fc is None:
            rows.append({})
            continue
        hz, lz = sorted((fc.high_zone[0], fc.high_zone[2])), sorted((fc.low_zone[0], fc.low_zone[2]))
        k = fc.sketch()
        side = SIDE_OF[fc.top]
        th, tl = r["Máximo"] > fc.pwh, r["Mínimo"] < fc.pwl
        side_ok = {"pwh": th and not tl, "pwl": tl and not th, "ambos": th and tl, "ninguno": not th and not tl}[side]
        bull = k.close >= k.open
        first_low = r["Primero se hizo"] == "Mínimo"
        dmax, dmin = DIA_IDX[r["Día del máximo"]], DIA_IDX[r["Día del mínimo"]]
        man, exp = (dmin, dmax) if first_low else (dmax, dmin)
        lens = first_low == bull and man <= 2 <= exp                   # manipulación lun-mié y explosión mié-vie, en el sentido previsto
        real = r.get("Relación con sem. anterior (CRT)")
        checks = {"¿Lado previsto?": side_ok, "¿Acertó la relación CRT?": real == CRT_NAMES[fc.top] if isinstance(real, str) else None,
                  "¿Máximo en su zona?": hz[0] <= r["Máximo"] <= hz[1], "¿Mínimo en su zona?": lz[0] <= r["Mínimo"] <= lz[1],
                  "¿Día del máximo?": dmax == k.high_day, "¿Día del mínimo?": dmin == k.low_day, "¿Patrón de la lente?": lens}
        naive = {"¿Lado previsto?": th and not tl, "¿Acertó la relación CRT?": real == CRT_NAMES[3] if isinstance(real, str) else None,
                 "¿Máximo en su zona?": checks["¿Máximo en su zona?"], "¿Mínimo en su zona?": checks["¿Mínimo en su zona?"],
                 "¿Día del máximo?": dmax == 4, "¿Día del mínimo?": dmin == 0, "¿Patrón de la lente?": first_low and man <= 2 <= exp}
        nv = {c: v for c, v in naive.items() if v is not None}
        NAIVE.append(sum(WEIGHTS[c] for c, v in nv.items() if v) / sum(WEIGHTS[c] for c in nv))
        valid = {c: v for c, v in checks.items() if v is not None}
        grade = sum(WEIGHTS[c] for c, v in valid.items() if v) / sum(WEIGHTS[c] for c in valid)
        rows.append({PRED: fc.summary(fmt), LENS: fc.lens_text(fmt), **{c: yes(v) for c, v in valid.items()},
                     GRADE: grade, "Valoración": "Alta" if grade >= 0.7 else "Media" if grade >= 0.4 else "Baja"})
    extra = pd.DataFrame(rows, index=sem.index)
    pos = list(sem.columns).index("Tipo de vela semanal") + 1
    for j, name in enumerate([PRED, LENS, GRADE, "Valoración", *WEIGHTS]):
        sem.insert(pos + j, name, extra[name] if name in extra else "")
    nxt = trading_monday(pd.Timestamp.now(tz="America/New_York").tz_localize(None).to_pydatetime())
    prev = w[w["week"] < pd.Timestamp(nxt)]
    fc = predict(prev["open"], prev["high"], prev["low"], prev["close"], nxt)
    return f"Predicción semana del {nxt:%d/%m/%Y} (desde el cierre del viernes): {fc.summary(fmt)}" if fc else None


def run(symbol: str, parquet: str | None = None, csv: str | None = None, source: str | None = None,
        out: str | None = None) -> Path:
    ticker, pip, unit, decimals = ASSETS.get(symbol, ("", 0.0001, "pips", 5))
    if not (parquet or csv):
        csv = str(VELAS / symbol / "h1_yahoo.csv")
        source = source or f"Yahoo Finance ({ticker})"
    sem, dias = analyse(load(parquet, csv), pip)
    nxt = add_predictions(sem, symbol, decimals)
    path = Path(out) if out else VELAS / symbol / f"revision_semanal_{symbol}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    build_excel(sem, dias, path, symbol, source or "PU Prime (MT5)", pip, unit, decimals, nxt)
    print(f"{path}: {len(sem)} semanas")
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--parquet", help="velas de 1 h de MT5 (hora del servidor), p. ej. analisis/1h/puprime/EURUSD.parquet")
    ap.add_argument("--csv", help="velas de 1 h en UTC: ts, open, high, low, close")
    ap.add_argument("--simbolo", default="EURUSD", help=f"uno de {', '.join(ASSETS)} (u otro con --pip)")
    ap.add_argument("--todos", action="store_true", help="todos los activos de velas/")
    ap.add_argument("--fuente", default=None)
    ap.add_argument("--salida", default=None)
    args = ap.parse_args()
    if args.todos:
        for symbol in ASSETS:
            run(symbol)
    else:
        run(args.simbolo, args.parquet, args.csv, args.fuente, args.salida)


if __name__ == "__main__":
    main()

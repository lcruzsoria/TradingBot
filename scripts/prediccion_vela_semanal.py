"""¿Se puede predecir la vela de la semana siguiente con las velas anteriores? (perfil CRTology, predicción del domingo)

Construye las velas semanales con las velas diarias de Yahoo (velas/<ACTIVO>/d1_yahoo.csv), y para cada semana predice,
solo con lo que se sabe el domingo antes de abrir (las semanas anteriores):
  - dirección (alcista / bajista), tipo de vela (las 7 formas de revision_semanal.py), forma sin dirección
    (llena / con reversión / indecisión), relación con el rango de la semana anterior (CRT) y qué extremo se hace primero.
Métodos: clase más frecuente (base), repetir la semana anterior, Markov (lo que más ha seguido al tipo de la semana
anterior), regresión logística y bosque aleatorio, con validación walk-forward: cada año se predice con un modelo
entrenado solo con los años anteriores (de todos los activos juntos y de cada activo por separado).

    uv run --with scikit-learn --with openpyxl python scripts/prediccion_vela_semanal.py
Escribe velas/prediccion_vela_semanal.xlsx y la predicción de la semana que empieza.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from revision_semanal import ASSETS, CRT, TIPOS, VELAS, candle_type, crt_relation  # noqa: E402

FORMA = {"Alcista llena": "Llena", "Bajista llena": "Llena", "Alcista: baja y luego sube": "Con reversión",
         "Bajista: sube y luego baja": "Con reversión", "Pin bar alcista": "Indecisión / pin", "Pin bar bajista": "Indecisión / pin",
         "Indecisión (doji)": "Indecisión / pin"}
TARGETS = {"direccion": "Dirección", "tipo": "Tipo de vela", "forma": "Forma (sin dirección)", "crt": "Relación CRT",
           "primero": "Extremo que se hace primero"}
FIRST_TEST_YEAR = 2010


def weekly(symbol: str) -> pd.DataFrame:
    d = pd.read_csv(VELAS / symbol / "d1_yahoo.csv")
    day = (pd.to_datetime(d["ts"], unit="s") + pd.Timedelta(hours=12)).dt.normalize()
    d = d.assign(day=day, dow=day.dt.dayofweek)
    d = d[d["dow"] != 5]                                                     # sábado fuera; el domingo cuenta para la semana siguiente
    d["week"] = (d["day"] - pd.to_timedelta(d["dow"], unit="D")).where(d["dow"] != 6, d["day"] + pd.Timedelta(days=1))
    rows = []
    for wk, g in d.groupby("week"):
        if len(g) < 3:                                                       # semana en curso (solo el domingo) fuera; festivos dentro
            continue
        g = g.reset_index(drop=True)
        o, h, l, c = g["open"].iloc[0], g["high"].max(), g["low"].min(), g["close"].iloc[-1]
        ih, il = int(g["high"].idxmax()), int(g["low"].idxmin())
        first = "Mínimo" if (il < ih or (il == ih and c > o)) else "Máximo"
        dow = g["dow"].where(g["dow"] != 6, 0)                           # el domingo cuenta como lunes
        rows.append({"week": wk, "open": o, "high": h, "low": l, "close": c, "primero": first,
                     "dia_max": int(dow.iloc[ih]), "dia_min": int(dow.iloc[il])})
    w = pd.DataFrame(rows)
    w["tipo"] = [candle_type(*r) for r in w[["open", "high", "low", "close"]].itertuples(index=False)]
    w["direccion"] = np.where(w["close"] >= w["open"], "Alcista", "Bajista")
    w["forma"] = w["tipo"].map(FORMA)
    w["crt"] = [None] + [crt_relation(w.at[i, "high"], w.at[i, "low"], w.at[i, "close"], w.at[i - 1, "high"], w.at[i - 1, "low"])
                         for i in range(1, len(w))]
    w["symbol"] = symbol
    return w


def features(w: pd.DataFrame) -> pd.DataFrame:
    """Lo que se sabe el domingo: todo calculado con semanas ya cerradas (desplazado 1)."""
    rng = w["high"] - w["low"]
    body = (w["close"] - w["open"]) / rng.replace(0, np.nan)
    clv = (w["close"] - w["low"]) / rng.replace(0, np.nan)
    up = (w["high"] - w[["open", "close"]].max(axis=1)) / rng.replace(0, np.nan)
    lo = (w[["open", "close"]].min(axis=1) - w["low"]) / rng.replace(0, np.nan)
    sign = np.sign(w["close"] - w["open"])
    streak = sign.groupby((sign != sign.shift()).cumsum()).cumcount() + 1
    f = pd.DataFrame({
        "cuerpo": body, "cierre_en_rango": clv, "mecha_sup": up, "mecha_inf": lo,
        "rango_rel": rng / rng.rolling(12).mean(),
        "racha": streak * sign,
        "ret_4": np.log(w["close"] / w["close"].shift(4)) / (rng.rolling(12).mean() / w["close"]),
        "ret_12": np.log(w["close"] / w["close"].shift(12)) / (rng.rolling(12).mean() / w["close"]),
        "pos_12": (w["close"] - w["low"].rolling(12).min()) / (w["high"].rolling(12).max() - w["low"].rolling(12).min()),
        "dir_1": sign, "dir_2": sign.shift(1), "dir_3": sign.shift(2),
    })
    for t in TIPOS:
        f[f"tipo_{t}"] = (w["tipo"] == t).astype(float)
    for t in CRT:
        f[f"crt_{t}"] = (w["crt"] == t).astype(float)
    f = f.shift(1)                                                           # solo información de semanas cerradas
    f["mes"] = w["week"].dt.month
    f["semana_mes"] = (w["week"].dt.day - 1) // 7
    return f


def walk_forward(data: pd.DataFrame, feats: list[str], target: str, pooled: bool) -> pd.DataFrame:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    data = data.dropna(subset=feats + [target])
    out = []
    years = sorted(y for y in data["week"].dt.year.unique() if y >= FIRST_TEST_YEAR)
    groups = [None] if pooled else sorted(data["symbol"].unique())
    for sym in groups:
        d = data if sym is None else data[data["symbol"] == sym]
        for y in years:
            train, test = d[d["week"].dt.year < y], d[d["week"].dt.year == y]
            if len(test) == 0 or train[target].nunique() < 2:
                continue
            res = test[["symbol", "week", target]].copy()
            res["base"] = train[target].mode().iloc[0]
            res["repetir"] = test["prev_" + target].values
            trans = train.groupby("prev_" + target)[target].agg(lambda s: s.mode().iloc[0])
            res["markov"] = test["prev_" + target].map(trans).fillna(res["base"]).values
            logit = make_pipeline(StandardScaler(), LogisticRegression(C=0.3, max_iter=2000))
            logit.fit(train[feats], train[target])
            res["logistica"] = logit.predict(test[feats])
            res["p_logistica"] = logit.predict_proba(test[feats]).max(axis=1)
            forest = RandomForestClassifier(n_estimators=300, max_depth=4, min_samples_leaf=20, random_state=0, n_jobs=-1)
            forest.fit(train[feats], train[target])
            res["bosque"] = forest.predict(test[feats])
            res["p_bosque"] = forest.predict_proba(test[feats]).max(axis=1)
            out.append(res)
    return pd.concat(out, ignore_index=True)


METHODS = {"base": "Clase más frecuente", "repetir": "Repetir la semana anterior", "markov": "Markov (tras el tipo anterior)",
           "logistica": "Regresión logística", "bosque": "Bosque aleatorio"}


def score(res: pd.DataFrame, target: str) -> dict:
    from scipy.stats import binomtest
    n = len(res)
    out = {"Semanas": n}
    base_acc = (res["base"] == res[target]).mean()
    for m, name in METHODS.items():
        hits = int((res[m] == res[target]).sum())
        out[name] = hits / n
        if m != "base":
            out[f"p {name}"] = binomtest(hits, n, base_acc, alternative="greater").pvalue
    return out


def main() -> None:
    weeks, feats = [], []
    for sym in ASSETS:
        if not (VELAS / sym / "d1_yahoo.csv").exists():
            continue
        w = weekly(sym)
        f = features(w)
        feats = list(f.columns)
        w = pd.concat([w, f], axis=1)
        for t in TARGETS:
            w["prev_" + t] = w[t].shift(1)
        weeks.append(w.iloc[13:])
    data = pd.concat(weeks, ignore_index=True)
    print(f"{len(data)} semanas de {data['symbol'].nunique()} activos ({data['week'].min():%Y} - {data['week'].max():%Y})")

    summary, detail, latest = [], {}, []
    for target, label in TARGETS.items():
        for pooled in (True, False):
            res = walk_forward(data, feats, target, pooled)
            scope = "Todos los activos juntos" if pooled else "Cada activo por separado"
            for sym, g in [("Todos", res)] + list(res.groupby("symbol")):
                row = {"Qué se predice": label, "Entrenamiento": scope, "Activo": sym} | score(g, target)
                summary.append(row)
            if pooled:
                detail[label] = res
        # confianza: aciertos de la logística cuando está más segura (entrenamiento conjunto)
    summ = pd.DataFrame(summary)

    # predicción de la semana que empieza (modelo conjunto entrenado con todo)
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    for sym in data["symbol"].unique():
        w = weekly(sym)
        f = features(pd.concat([w, w.iloc[-1:].assign(week=w["week"].iloc[-1] + pd.Timedelta(days=7))], ignore_index=True))
        row = {"Activo": sym, "Semana": (w["week"].iloc[-1] + pd.Timedelta(days=7)).date(),
               "Vela anterior": w["tipo"].iloc[-1]}
        for target, label in TARGETS.items():
            train = data.dropna(subset=feats + [target])
            m = make_pipeline(StandardScaler(), LogisticRegression(C=0.3, max_iter=2000)).fit(train[feats], train[target])
            p = m.predict_proba(f[feats].iloc[-1:])[0]
            order = np.argsort(p)[::-1]
            row[label] = f"{m.classes_[order[0]]} ({p[order[0]]:.0%})"
            row[f"{label}: 2ª opción"] = f"{m.classes_[order[1]]} ({p[order[1]]:.0%})"
        from tradingbot.skills.bias.semanal import predict
        dec = ASSETS[sym][3]
        fc = predict(w["open"], w["high"], w["low"], w["close"], row["Semana"])
        row["Predicción completa (Claude)"] = fc.summary(lambda x: f"{x:.{dec}f}") if fc else ""
        latest.append(row)
    latest = pd.DataFrame(latest)
    evid = evidencia(data)

    # la pista que sí funciona: el rango de la semana anterior frente a su media decide la relación CRT
    d = data.dropna(subset=["rango_rel", "crt"]).copy()
    d["Rango semana anterior"] = pd.qcut(d["rango_rel"], 3, labels=["Pequeño (tercio bajo)", "Normal", "Grande (tercio alto)"])
    pistas = pd.crosstab(d["Rango semana anterior"], d["crt"], normalize="index").reindex(columns=CRT)
    pistas["Semanas"] = d["Rango semana anterior"].value_counts().reindex(pistas.index).values
    pistas2 = pd.crosstab(d["prev_crt"], d["crt"], normalize="index").reindex(index=CRT, columns=CRT)
    pistas2["Semanas"] = d["prev_crt"].value_counts().reindex(CRT).values
    print(pistas.round(2).to_string())

    out = VELAS / "prediccion_vela_semanal.xlsx"
    with pd.ExcelWriter(out) as xw:
        summ.to_excel(xw, sheet_name="Resultados", index=False)
        latest.to_excel(xw, sheet_name="Predicción próxima semana", index=False)
        for name, df_ in evid.items():
            df_.to_excel(xw, sheet_name=name)
        pistas.to_excel(xw, sheet_name="CRT según rango anterior")
        pistas2.to_excel(xw, sheet_name="CRT según CRT anterior")
        for label, res in detail.items():
            conf = []
            for m in ("logistica", "bosque"):
                for q in (0.0, 0.5, 0.75, 0.9):
                    cut = res[f"p_{m}"].quantile(q)
                    sel = res[res[f"p_{m}"] >= cut]
                    conf.append({"Método": METHODS[m], "Solo el % más seguro": f"{1 - q:.0%}", "Semanas": len(sel),
                                 "Aciertos": (sel[m] == sel[res.columns[2]]).mean(),
                                 "Base en esas semanas": (sel["base"] == sel[res.columns[2]]).mean()})
            pd.DataFrame(conf).to_excel(xw, sheet_name=f"Confianza {label[:18]}", index=False)
    print(summ[summ["Activo"] == "Todos"].round(3).to_string())
    print(latest.to_string())
    format_excel(out)
    print(out)
    print(tabla_bot(data))


def evidencia(data: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Niveles de referencia (4 semanas y NWOG) y día del máximo y del mínimo: ¿aportan algo? (desde 2010)."""
    tol, sweep = 0.05, 0.20                   # el extremo se gira en el nivel: de 5 % por dentro a 20 % por fuera de la media
    rows = []
    for sym, w in data.groupby("symbol"):
        w = w.reset_index(drop=True)
        e = (w["high"] - w["low"]).rolling(12).mean().shift(1)
        for t in range(6, len(w)):
            if w["week"][t].year < 2010 or pd.isna(e[t]):
                continue
            lv = {}
            for k in range(1, 5):
                lv[f"sem{k}h"], lv[f"sem{k}l"] = w["high"][t - k], w["low"][t - k]
            for k in range(0, 5):
                a, b = w["close"][t - k - 1], w["open"][t - k]
                lv[f"nwog{k}t"], lv[f"nwog{k}b"], lv[f"nwog{k}c"] = max(a, b), min(a, b), (a + b) / 2
            rows.append((w["high"][t], w["low"][t], e[t], lv))
    out = []
    for name, keys in (("Máx./mín. de 4 semanas", "sem"), ("NWOG de esta y 4 semanas (techo, suelo, CE)", "nwog"), ("Todos", "")):
        res = {}
        for shift, label in ((0.0, "Niveles reales"), (None, "Mismos niveles desplazados ±0,35 y ±0,6 (control)")):
            hh = hl = n = 0
            for h, l, e, lv in rows:
                for s_ in ([0.0] if shift is not None else [-0.6, -0.35, 0.35, 0.6]):
                    p = np.array([v + s_ * e for k, v in lv.items() if k.startswith(keys)])
                    hh += ((h >= p - tol * e) & (h <= p + sweep * e)).any()
                    hl += ((l >= p - sweep * e) & (l <= p + tol * e)).any()
                    n += 1
            res[f"{label}: máximo"], res[f"{label}: mínimo"] = hh / n, hl / n
        out.append({"Niveles": name, **res})
    niveles = pd.DataFrame(out).set_index("Niveles")
    d = data[data["week"].dt.year >= 2010].dropna(subset=["crt"])
    dias = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"]
    lado = np.where(d["crt"].str.startswith("Exterior"), "Toma los dos",
                    np.where(d["crt"].isin(["Barre máximo y cierra dentro", "Rompe y cierra arriba"]), "Toma solo el PWH",
                             np.where(d["crt"] == "Interior", "Se queda dentro", "Toma solo el PWL")))
    dmax = pd.crosstab(lado, d["dia_max"], normalize="index").rename(columns=dict(enumerate(dias)))
    dmin = pd.crosstab(lado, d["dia_min"], normalize="index").rename(columns=dict(enumerate(dias)))
    dmax.loc["Todas"] = d["dia_max"].value_counts(normalize=True).sort_index().values
    dmin.loc["Todas"] = d["dia_min"].value_counts(normalize=True).sort_index().values
    a = data.dropna(subset=["crt", "prev_crt"])
    toma_h = a["crt"].isin(["Barre máximo y cierra dentro", "Rompe y cierra arriba", "Exterior (barre ambos)"])
    toma_l = a["crt"].isin(["Barre mínimo y cierra dentro", "Rompe y cierra abajo", "Exterior (barre ambos)"])
    prev = pd.DataFrame({"Vela -1 frente a -2": a["prev_crt"], "Semanas": 1, "Siguiente alcista": a["direccion"] == "Alcista",
                         "Toma el PWH": toma_h, "Toma el PWL": toma_l}).groupby("Vela -1 frente a -2").agg(
        {"Semanas": "sum", "Siguiente alcista": "mean", "Toma el PWH": "mean", "Toma el PWL": "mean"}).reindex(CRT)
    prev.loc["Todas"] = [len(a), (a["direccion"] == "Alcista").mean(), toma_h.mean(), toma_l.mean()]
    return {"Evidencia niveles": niveles, "Día del máximo": dmax, "Día del mínimo": dmin, "Vela -1 frente a -2": prev}


def tabla_bot(data: pd.DataFrame) -> str:
    """Tabla que usa el bot (tradingbot/skills/bias/semanal.py): relación CRT según el rango y el cierre de la semana anterior."""
    d = data.dropna(subset=["rango_rel", "cierre_en_rango", "crt"])
    cuts = tuple(round(float(x), 2) for x in d["rango_rel"].quantile([1 / 3, 2 / 3]))
    r = np.digitize(d["rango_rel"], cuts)
    c = np.digitize(d["cierre_en_rango"], (1 / 3, 2 / 3))
    lines = [f"RANGE_CUTS = {cuts}", f"WEEKS = {len(d)}", f"YEARS = ({d['week'].min().year}, {d['week'].max().year})", "TABLE = {"]
    for i in range(3):
        for j in range(3):
            g = d[(r == i) & (c == j)]
            probs = ", ".join(f"{(g['crt'] == k).mean():.3f}" for k in CRT)
            lines.append(f"    ({i}, {j}): ({len(g)}, ({probs})),")
    lines.append("}")
    up = (d["direccion"] == "Alcista").mean()
    lines.append(f"BULL_RATE = {up:.3f}")
    return "\n".join(lines)


def format_excel(path: Path) -> None:
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill
    wb = load_workbook(path)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                c.font = Font(name="Arial", bold=c.row == 1 or (c.column == 1 and ws.title.startswith("CRT")))
                if isinstance(c.value, float):
                    c.number_format = "0.000" if (ws.cell(1, c.column).value or "").startswith("p ") else "0.0%"
        for c in ws[1]:
            c.fill = PatternFill("solid", fgColor="DDEBF7")
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(max(len(str(x.value or "")) for x in col) + 2, 40)
        ws.freeze_panes = "B2"
    wb.save(path)


if __name__ == "__main__":
    main()

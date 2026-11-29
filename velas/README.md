# Velas para análisis (fuera del bot)

Una carpeta por activo con velas de 1 hora para análisis puntuales, sin pasar por el bot ni por MT5:

- `h1_yahoo.csv`: velas de 1 h de Yahoo Finance en UTC (ts en segundos epoch, open, high, low, close).
  EURUSD y GBPUSD desde feb-2024; NAS100 (NQ=F), DJ30 (YM=F), SP500 (ES=F), XAUUSD (GC=F) y XAGUSD (SI=F)
  desde jul-2024, con el futuro continuo de cada uno.
- `revision_semanal_<ACTIVO>.xlsx`: la revisión semanal de CRTology ep.1 (SS), generada con
  `uv run --with openpyxl python scripts/revision_semanal.py --todos`.

Para hacerla con las velas de PU Prime: ver el uso en `scripts/revision_semanal.py`.

## Predicción de la vela semanal (`d1_yahoo.csv`)

`d1_yahoo.csv` es el histórico diario largo de Yahoo, desde 2000 (2003 en las divisas). A partir de él, `scripts/prediccion_vela_semanal.py` construye las velas semanales y valida walk-forward desde 2010 si la vela de la semana se puede predecir el domingo con las semanas anteriores. El resultado se guarda en `prediccion_vela_semanal.xlsx`.

    uv run --with scikit-learn --with openpyxl --with scipy python scripts/prediccion_vela_semanal.py

- **Resultado:** la dirección, el tipo de vela, la forma y el extremo que se forma primero **no** se predicen mejor que la clase más frecuente.
- **Lo único que se puede predecir:** la relación CRT con la semana anterior, con un acierto del 36 % frente al 28 % de la clase más frecuente. Depende sobre todo del rango de la semana anterior: tras una semana de rango grande es más probable una semana interior, y tras una de rango pequeño, una que rompe o barre ambos extremos.

# Velas para análisis (fuera del bot)

Una carpeta por activo con velas de 1 hora para análisis puntuales, sin pasar por el bot ni por MT5:

- `h1_yahoo.csv`: velas de 1 h de Yahoo Finance en UTC (ts en segundos epoch, open, high, low, close).
  EURUSD y GBPUSD desde feb-2024; NAS100 (NQ=F), DJ30 (YM=F), SP500 (ES=F), XAUUSD (GC=F) y XAGUSD (SI=F)
  desde jul-2024, con el futuro continuo de cada uno.
- `revision_semanal_<ACTIVO>.xlsx`: la revisión semanal de CRTology ep.1 (SS), generada con
  `uv run --with openpyxl python scripts/revision_semanal.py --todos`.

Para hacerla con las velas de PU Prime: ver el uso en `scripts/revision_semanal.py`.

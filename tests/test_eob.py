from tradingbot.skills.levels.eob import find_eob

# Captura 1: blanca con mechas largas (o 100, h 106, l 95, c 104.5); negra que abre en 104.5 y cierra bajo 95
MECHA_BEAR = ([100, 104.5], [106, 104.6], [95, 92], [104.5, 92.5])
# Su espejo: negra (o 104.5, h 110, l 99, c 100); blanca que abre en 100 y cierra sobre 110
MECHA_BULL = ([104.5, 100], [110, 112], [99, 99.8], [100, 111])
# Captura 2: negra (o 104, h 108, l 98, c 101); negra cuya mecha superior (100.8 -> 105) cubre el cuerpo 101-104
CUERPO_BEAR = ([104, 100.8], [108, 105], [98, 98.5], [101, 99])      # sin barrer el mínimo de C1 (98)
# Su espejo: blanca (o 101, c 104); blanca cuya mecha inferior (100 -> 104.2) cubre el cuerpo 101-104
CUERPO_BULL = ([101, 104.2], [107, 106], [97, 100], [104, 105.5])   # sin barrer el máximo de C1 (107)


def test_mecha_bajista_como_en_la_primera_captura():
    [e] = find_eob(*MECHA_BEAR)
    assert (e.index, e.side, e.kind, e.x0, e.lo, e.hi) == (1, "bear", "mecha", 0, 95, 100)   # mecha inferior de la blanca


def test_mecha_alcista_envuelve_la_mecha_superior_de_la_negra():
    [e] = find_eob(*MECHA_BULL)
    assert (e.side, e.kind, e.x0, e.lo, e.hi) == ("bull", "mecha", 0, 104.5, 110)


def test_cuerpo_bajista_como_en_la_segunda_captura():
    [e] = find_eob(*CUERPO_BEAR)
    assert (e.index, e.side, e.kind, e.x0, e.lo, e.hi) == (1, "bear", "cuerpo", 1, 100.8, 105)   # su mecha superior


def test_cuerpo_alcista_espejo():
    [e] = find_eob(*CUERPO_BULL)
    assert (e.side, e.kind, e.x0, e.lo, e.hi) == ("bull", "cuerpo", 1, 100, 104.2)


def test_no_es_eob_si_no_envuelve_o_no_cubre_del_todo():
    assert find_eob([100, 104.5], [106, 104.6], [95, 94], [104.5, 96]) == []      # el cuerpo no llega al mínimo
    assert find_eob([104.5, 104], [106, 104.6], [95, 92], [100, 92.5]) == []      # dos negras sin mecha que cubra
    assert find_eob([104, 100.8], [108, 103], [98, 90], [101, 91]) == []          # la mecha no llega al techo del cuerpo
    assert find_eob([104, 102], [108, 105], [98, 90], [101, 91]) == []            # abre dentro del cuerpo anterior


def test_solo_las_ultimas_n_velas():
    o, h, l, c = (x * 3 for x in MECHA_BEAR)
    assert [e.index for e in find_eob(o, h, l, c, None)] == [1, 3, 5]
    assert [e.index for e in find_eob(o, h, l, c, 2)] == [5]


def test_filtro_de_mecha_minima():
    # MECHA_BEAR: mecha inferior de C1 = 5 de un rango de 11 (45 %)
    assert len(find_eob(*MECHA_BEAR, min_wick_pct=45)) == 1
    assert find_eob(*MECHA_BEAR, min_wick_pct=46) == []
    # CUERPO_BEAR: mecha superior de C2 = 4.2 de un rango de 6.5 (64,6 %)
    assert len(find_eob(*CUERPO_BEAR, min_wick_pct=64)) == 1
    assert find_eob(*CUERPO_BEAR, min_wick_pct=65) == []
    assert len(find_eob(*CUERPO_BEAR, min_wick_pct=0)) == 1


def test_45m_se_agrupa_desde_15m_empezando_a_las_18_ny():
    import pandas as pd
    from tradingbot.skills.feed.datasource import aggregate_candles
    from tradingbot.timeframes import SESSION_ANCHORED, base_timeframe
    assert base_timeframe("45m") == "15m"
    ts = [3600 + k * 900 for k in range(6)]                                   # 01:00 del servidor = 18:00 NY
    df = pd.DataFrame({"ts": ts, "open": range(6), "high": range(1, 7), "low": range(6), "close": range(6),
                       "tick_volume": [1] * 6})
    out = aggregate_candles(df, 2700, day_offset=SESSION_ANCHORED["45m"])
    assert list(out["ts"]) == [3600, 3600 + 2700] and list(out["open"]) == [0, 3] and list(out["close"]) == [2, 5]


def test_cuerpo_que_barre_el_otro_extremo_no_vale():
    """EOB «cuerpo» bajista cuyo mínimo baja del de la anterior (barrido del mínimo: señal alcista) y su espejo."""
    from tradingbot.skills.levels.eob import find_eob
    # bajista: C1 cuerpo 100-110 (mín. 90); C2 negra abre 98, máx. 112, cierra 92
    ok = find_eob([100, 98], [112, 112], [90, 91], [110, 92], None)
    sweep = find_eob([100, 98], [112, 112], [90, 89], [110, 92], None)
    assert [(e.kind, e.side) for e in ok] == [("cuerpo", "bear")]
    assert not [e for e in sweep if e.kind == "cuerpo"]
    # alcista (espejo): C1 cuerpo 100-110 (máx. 120); C2 blanca abre 112, mín. 98, cierra 118
    ok = find_eob([110, 112], [120, 119], [98, 98], [100, 118], None)
    sweep = find_eob([110, 112], [120, 121], [98, 98], [100, 118], None)
    assert [(e.kind, e.side) for e in ok] == [("cuerpo", "bull")]
    assert not [e for e in sweep if e.kind == "cuerpo"]

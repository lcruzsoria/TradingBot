from tradingbot.skills.levels.eob import find_eob, wick_zone

# Captura: blanca con mechas largas (o 100, h 106, l 95, c 104.5); negra que abre en 104.5 y cierra bajo 95
BEAR = ([100, 104.5], [106, 104.6], [95, 92], [104.5, 92.5])
# Espejo: negra (o 104.5, h 110, l 99, c 100); blanca que abre en 100 y cierra sobre 110
BULL = ([104.5, 100], [110, 112], [99, 99.8], [100, 111])


def test_eob_bajista_como_en_la_captura():
    assert find_eob(*BEAR) == [(1, "bear")]
    assert wick_zone(BEAR[0], BEAR[1], BEAR[2], 1, "bear") == (95, 100)     # mecha inferior de la blanca


def test_eob_alcista_envuelve_la_mecha_superior_de_la_negra():
    assert find_eob(*BULL) == [(1, "bull")]
    assert wick_zone(BULL[0], BULL[1], BULL[2], 1, "bull") == (104.5, 110)


def test_no_es_eob_si_el_cuerpo_no_envuelve_toda_la_mecha():
    assert find_eob([100, 104.5], [106, 104.6], [95, 94], [104.5, 96]) == []      # no llega al mínimo
    assert find_eob([100, 99], [106, 99.5], [95, 92], [104.5, 92.5]) == []        # abre por debajo de la base del cuerpo
    assert find_eob([104.5, 104], [106, 104.6], [95, 92], [100, 92.5]) == []      # las dos negras
    assert find_eob([104.5, 105], [110, 112], [99, 99.8], [100, 111]) == []       # la blanca abre dentro de la mecha


def test_solo_las_ultimas_n_velas():
    o, h, l, c = (x * 3 for x in BEAR)
    assert [i for i, _ in find_eob(o, h, l, c, None)] == [1, 3, 5]
    assert [i for i, _ in find_eob(o, h, l, c, 2)] == [5]

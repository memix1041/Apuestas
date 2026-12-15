import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from nba import backtest, espn, modelo, props

HOY = datetime(2026, 12, 14, 0, 30, tzinfo=timezone.utc)


def juegos_equipo(resultados, ultimo_dias_atras=2):
    """resultados: (pf, pc, es_local) del más antiguo al más reciente."""
    n = len(resultados)
    return [{"fecha": HOY - timedelta(days=ultimo_dias_atras + 2 * (n - 1 - i)),
             "local": loc, "pf": pf, "pc": pc} for i, (pf, pc, loc) in enumerate(resultados)]


class TestMomios(unittest.TestCase):
    def test_conversiones(self):
        self.assertAlmostEqual(modelo.americano_a_decimal(-110), 1.9090909, places=5)
        self.assertAlmostEqual(modelo.americano_a_decimal(150), 2.5)
        self.assertAlmostEqual(modelo.sin_vig(-110, -110)[0], 0.5)
        self.assertAlmostEqual(modelo.valor_esperado(0.5, 100), 0.0)
        self.assertEqual(modelo.kelly(0.4, -110), 0.0)
        self.assertAlmostEqual(modelo.prob_a_americano(0.6), -150)

    def test_parse_momios_formatos(self):
        m = espn.parse_momios([{
            "moneyline": {"home": {"close": {"odds": "-200"}}, "away": {"close": {"odds": "+170"}}},
            "pointSpread": {"home": {"close": {"line": "-5.5", "odds": "-110"}},
                            "away": {"close": {"line": "+5.5", "odds": "-110"}}},
            "total": {"over": {"close": {"line": "o221.5", "odds": "-105"}},
                      "under": {"close": {"line": "u221.5", "odds": "EVEN"}}}}])
        self.assertEqual((m["ml_local"], m["ml_visita"]), (-200, 170))
        self.assertEqual((m["spread_local"], m["total"]), (-5.5, 221.5))
        self.assertEqual((m["precio_over"], m["precio_under"]), (-105, 100))
        m = espn.parse_momios([{"overUnder": 234.5, "spread": -1.5, "overOdds": -115.0,
                                "homeTeamOdds": {"moneyLine": -122, "spreadOdds": -110.0},
                                "awayTeamOdds": {"moneyLine": 103}}])
        self.assertEqual((m["ml_local"], m["spread_local"], m["precio_over"]), (-122, -1.5, -115))


class TestModelo(unittest.TestCase):
    def setUp(self):
        self.f = modelo.perfil_equipo("F", juegos_equipo([(120, 105, i % 2 == 0) for i in range(20)]), HOY)
        self.d = modelo.perfil_equipo("D", juegos_equipo([(100, 112, i % 2 == 0) for i in range(20)], 1), HOY)

    def test_perfil(self):
        self.assertTrue(self.d.back_to_back)
        self.assertEqual(self.f.racha_ult10, "10-0")

    def test_solo_modelo_ve_valor(self):
        with mock.patch.multiple(modelo, W_MARGEN=1.0, W_TOTAL=1.0):
            a = modelo.analizar(self.f, self.d, {"ml_local": -180, "ml_visita": 155,
                                                 "spread_local": -4.5, "total": 225.5}, 110)
        self.assertGreater(a["margen_local"], 15)
        self.assertTrue(any(x.es_valor and x.seleccion.startswith("F") for x in a["apuestas"]))

    def test_solo_mercado_no_ve_valor(self):
        with mock.patch.multiple(modelo, W_MARGEN=0.0, W_TOTAL=0.0):
            a = modelo.analizar(self.f, self.d, {"ml_local": -180, "ml_visita": 155,
                                                 "spread_local": -4.5, "total": 225.5}, 110)
        self.assertAlmostEqual(a["margen_local"], 4.5)
        self.assertAlmostEqual(a["total"], 225.5)
        self.assertFalse(any(x.es_valor for x in a["apuestas"]))

    def test_lesiones_restan_al_equipo(self):
        estrella = {"gp": 20, "min": 36, "pts": 30, "fgm": 10, "fga": 20, "ftm": 7, "fta": 8,
                    "oreb": 1, "dreb": 6, "ast": 8, "stl": 1, "blk": 1, "tov": 3, "pf": 2}
        pts, det = modelo.ajuste_lesiones([{"jugador": "Estrella", "estado": "Out"}],
                                          {"Estrella": estrella}, 20)
        self.assertGreater(pts, 3)
        self.assertIn("Estrella", det[0])
        # Si casi no ha jugado, el rating ya lo refleja: ajuste pequeño
        pts2, _ = modelo.ajuste_lesiones([{"jugador": "Estrella", "estado": "Out"}],
                                         {"Estrella": {**estrella, "gp": 2}}, 20)
        self.assertLess(pts2, pts / 5)
        with mock.patch.multiple(modelo, W_MARGEN=1.0):
            sin = modelo.analizar(self.f, self.d, {}, 110)["margen_local"]
            con = modelo.analizar(self.f, self.d, {}, 110, les_local=pts)["margen_local"]
        self.assertAlmostEqual(sin - con, pts)

    def test_sin_historial(self):
        vacio = modelo.perfil_equipo("X", [], HOY)
        a = modelo.analizar(vacio, vacio, {}, 114)
        self.assertAlmostEqual(a["margen_local"], modelo.VENTAJA_LOCAL)
        self.assertEqual(a["apuestas"], [])


class TestBacktest(unittest.TestCase):
    def test_peso_optimo(self):
        real = [10, -4, 6, 0]
        self.assertAlmostEqual(backtest._peso_optimo(real, real, [0, 0, 0, 0]), 1.0)
        self.assertAlmostEqual(backtest._peso_optimo(real, [0, 0, 0, 0], real), 0.0)

    def test_record_contra_linea(self):
        g, p = backtest._record_contra_linea([5, -5, 3], [4, 4, 0], [0, 0, 0], 2)
        self.assertEqual((g, p), (1, 1))


def juego_falso(i, pts_estrella):
    return {"local": {"id": "1"}, "visita": {"id": "2"},
            "dt": HOY - timedelta(days=30 - i),
            "box": [{"team_id": "1", "jugador": "Estrella", "min": 34, "pts": pts_estrella,
                     "reb": 8, "ast": 6, "tpm": 3, "stl": 1, "blk": 0, "tov": 2},
                    {"team_id": "2", "jugador": "Rival", "min": 30, "pts": 15,
                     "reb": 5, "ast": 3, "tpm": 1, "stl": 1, "blk": 0, "tov": 2}]}


class TestProps(unittest.TestCase):
    def test_proyeccion_y_probabilidades(self):
        temp = props.Temporada()
        for i in range(12):
            temp.agregar(juego_falso(i, 25 + (i % 3)))
        pr = props.proyectar(temp, "Estrella", "2")
        self.assertAlmostEqual(pr.minutos, 34)
        self.assertTrue(20 < pr.valores["pts"] < 32)
        with mock.patch.dict(props.Z_CUANTILES, {}, clear=True):
            po, pu = props.prob_over_under(pr, "pts", pr.valores["pts"])
            self.assertAlmostEqual(po, 0.5, places=2)
            po, pu = props.prob_over_under(pr, "pts", 26)       # línea entera: push
            self.assertLess(po + pu, 1)
        # Con cuantiles sesgados (mediana < media) el Over pierde probabilidad
        z = [(-3 + 6 * i / 100) - 0.3 for i in range(101)]
        with mock.patch.dict(props.Z_CUANTILES, {"pts": z}):
            po, _ = props.prob_over_under(pr, "pts", pr.valores["pts"])
        self.assertLess(po, 0.5)
        self.assertIsNone(props.proyectar(temp, "Nadie", "2"))

    def test_parse_boxscore(self):
        data = {"boxscore": {"players": [{"team": {"id": "11"}, "statistics": [{
            "keys": ["minutes", "points", "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
                     "rebounds", "assists"],
            "athletes": [
                {"athlete": {"displayName": "A"}, "stats": ["33", "38", "3-6", "2", "4"]},
                {"athlete": {"displayName": "B"}, "stats": [], "didNotPlay": True}]}]}]}}
        f = espn.parse_boxscore(data)
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["pts"], f[0]["tpm"], f[0]["reb"]), (38, 3, 2))

    def test_leer_lineas(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
            f.write("jugador,mercado,linea,over,under\nA,Puntos,24.5,-115,\nB,3pm,2.5,+120,-150\n")
        try:
            l = props.leer_lineas(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual([x["mercado"] for x in l], ["pts", "tpm"])
        self.assertEqual(l[0]["under"], -110)


class TestFinAFin(unittest.TestCase):
    def test_reporte(self):
        temporada = []
        for i in range(10):
            temporada.append({
                "id": str(i), "dt": HOY - timedelta(days=20 - 2 * i), "fecha": "",
                "local": {"id": "1", "puntos": 118.0}, "visita": {"id": "2", "puntos": 106.0},
                "momios": {}, "box": []})
        hoy = [{"id": "99", "fecha": "2026-12-15T00:30Z", "estado": "7:30 PM ET",
                "local": {"id": "1", "nombre": "Equipo Fuerte", "abrev": "FUE", "record": "10-0"},
                "visita": {"id": "2", "nombre": "Equipo Débil", "abrev": "DEB", "record": "0-10"},
                "momios": {"casa": "Casa", "ml_local": -400, "ml_visita": 320,
                           "spread_local": -9.5, "total": 224.5}}]
        lesiones = {"Equipo Débil": [{"jugador": "Jugador X", "estado": "Out"}]}
        stats = {"2": {"Jugador X": {"gp": 10, "min": 34, "pts": 25, "fgm": 9, "fga": 18,
                                     "ast": 5, "dreb": 5}}}

        import analizar_nba
        out = io.StringIO()
        with mock.patch.object(espn, "partidos_del_dia", return_value=hoy), \
             mock.patch.object(backtest, "cargar_temporada", return_value=temporada), \
             mock.patch.object(espn, "lesiones", return_value=lesiones), \
             mock.patch.object(espn, "estadisticas_jugadores", side_effect=lambda t: stats.get(t, {})), \
             mock.patch("sys.argv", ["analizar_nba.py", "--fecha", "2026-12-14"]), \
             redirect_stdout(out):
            self.assertEqual(analizar_nba.main(), 0)
        texto = out.getvalue()
        self.assertIn("Equipo Fuerte", texto)
        self.assertIn("Jugador X (Out", texto)
        self.assertIn("APUESTAS CON VALOR", texto)


if __name__ == "__main__":
    unittest.main()

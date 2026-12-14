import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

from nba import espn, modelo

HOY = datetime(2026, 12, 14, 0, 30, tzinfo=timezone.utc)


def calendario(team_id, rival_id, resultados, ultimo_dias_atras=2):
    """resultados: lista de (pf, pc, es_local), del más antiguo al más reciente."""
    eventos = []
    n = len(resultados)
    for i, (pf, pc, loc) in enumerate(resultados):
        f = HOY - timedelta(days=ultimo_dias_atras + 2 * (n - 1 - i))
        eventos.append({"date": f.isoformat().replace("+00:00", "Z"), "competitions": [{
            "status": {"type": {"completed": True}},
            "competitors": [
                {"id": team_id, "homeAway": "home" if loc else "away",
                 "score": {"value": pf, "displayValue": str(pf)}},
                {"id": rival_id, "homeAway": "away" if loc else "home", "score": str(pc)},
            ]}]})
    return {"events": eventos}


SCOREBOARD = {"events": [{
    "id": "1", "date": "2026-12-15T00:30Z",
    "competitions": [{
        "status": {"type": {"shortDetail": "7:30 PM ET"}},
        "competitors": [
            {"homeAway": "home", "team": {"id": "1", "displayName": "Equipo Fuerte",
                                          "abbreviation": "FUE"},
             "records": [{"type": "total", "summary": "20-5"}]},
            {"homeAway": "away", "team": {"id": "2", "displayName": "Equipo Débil",
                                          "abbreviation": "DEB"},
             "records": [{"type": "total", "summary": "5-20"}]},
        ],
        "odds": [{"provider": {"name": "Casa"}, "overUnder": 225.5, "spread": -4.5,
                  "homeTeamOdds": {"moneyLine": -180}, "awayTeamOdds": {"moneyLine": 155}}],
    }]}]}


class TestMomios(unittest.TestCase):
    def test_conversiones(self):
        self.assertAlmostEqual(modelo.americano_a_decimal(-110), 1.9090909, places=5)
        self.assertAlmostEqual(modelo.americano_a_decimal(150), 2.5)
        a, b = modelo.sin_vig(-110, -110)
        self.assertAlmostEqual(a, 0.5)
        self.assertAlmostEqual(modelo.valor_esperado(0.5, 100), 0.0)
        self.assertEqual(modelo.kelly(0.4, -110), 0.0)
        self.assertAlmostEqual(modelo.prob_a_americano(0.6), -150)

    def test_parse_momios_formato_nuevo(self):
        m = espn.parse_momios([{
            "moneyline": {"home": {"close": {"odds": "-200"}}, "away": {"close": {"odds": "+170"}}},
            "pointSpread": {"home": {"close": {"line": "-5.5", "odds": "-110"}},
                            "away": {"close": {"line": "+5.5", "odds": "-110"}}},
            "total": {"over": {"close": {"line": "o221.5", "odds": "-105"}},
                      "under": {"close": {"line": "u221.5", "odds": "EVEN"}}}}])
        self.assertEqual((m["ml_local"], m["ml_visita"]), (-200, 170))
        self.assertEqual((m["spread_local"], m["total"]), (-5.5, 221.5))
        self.assertEqual((m["precio_over"], m["precio_under"]), (-105, 100))


class TestModelo(unittest.TestCase):
    def test_equipo_mejor_es_favorito_y_b2b(self):
        cal_f = calendario("1", "9", [(120, 105, i % 2 == 0) for i in range(20)])
        cal_d = calendario("2", "9", [(100, 112, i % 2 == 0) for i in range(20)],
                           ultimo_dias_atras=1)
        jf = espn.parse_calendario(cal_f, "1", HOY)
        jd = espn.parse_calendario(cal_d, "2", HOY)
        self.assertEqual(len(jf), 20)
        f = modelo.perfil_equipo("F", jf, HOY)
        d = modelo.perfil_equipo("D", jd, HOY)
        self.assertTrue(d.back_to_back)
        self.assertEqual(f.racha_ult10, "10-0")
        a = modelo.analizar(f, d, {"ml_local": -180, "ml_visita": 155, "spread_local": -4.5,
                                   "total": 225.5}, 110)
        self.assertGreater(a["margen_local"], 15)
        self.assertGreater(a["prob_local"], 0.9)
        valor = [x for x in a["apuestas"] if x.es_valor]
        self.assertIn("F", {x.seleccion.split()[0] for x in valor})

    def test_sin_historial(self):
        vacio = modelo.perfil_equipo("X", [], HOY)
        a = modelo.analizar(vacio, vacio, {}, 114)
        self.assertAlmostEqual(a["margen_local"], modelo.VENTAJA_LOCAL)
        self.assertEqual(a["apuestas"], [])


class TestFinAFin(unittest.TestCase):
    def test_reporte(self):
        def falso_get(url, timeout=20):
            if "scoreboard" in url:
                return SCOREBOARD
            if "teams/1/" in url:
                return calendario("1", "9", [(118, 108, i % 2 == 0) for i in range(25)])
            if "teams/2/" in url:
                return calendario("2", "9", [(104, 113, i % 2 == 0) for i in range(25)])
            if "injuries" in url:
                return {"injuries": [{"displayName": "Equipo Débil", "injuries": [
                    {"athlete": {"displayName": "Jugador X"}, "status": "Out"}]}]}
            raise AssertionError(url)

        import analizar_nba
        out = io.StringIO()
        with mock.patch.object(espn, "_get", falso_get), \
             mock.patch("sys.argv", ["analizar_nba.py", "--fecha", "2026-12-14"]), \
             redirect_stdout(out):
            self.assertEqual(analizar_nba.main(), 0)
        texto = out.getvalue()
        print(texto)
        self.assertIn("Equipo Fuerte", texto)
        self.assertIn("Jugador X (Out)", texto)
        self.assertIn("APUESTAS CON VALOR", texto)


if __name__ == "__main__":
    unittest.main()

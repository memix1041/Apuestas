"""Proyecciones de props de jugadores (puntos, rebotes, asistencias, triples, PRA).

Proyección = ritmo por minuto (65 % temporada + 35 % últimos 10)
           × minutos esperados (mitad últimos 5, mitad temporada)
           × factor del rival (lo que permite ese rival frente a la media, a medias).
Distribución: la de los errores reales del backtest, z = (real - proy) / sqrt(proy),
guardada como percentiles en nba/calibracion.json (capta que las stats están sesgadas
a la derecha: la mediana queda por debajo de la media). Sin calibración usa una Normal.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from math import sqrt
from statistics import mean

from nba import modelo

MERCADOS = {"pts": "Puntos", "reb": "Rebotes", "ast": "Asistencias", "tpm": "Triples",
            "pra": "Pts+Reb+Ast"}
ALIAS = {"puntos": "pts", "points": "pts", "rebotes": "reb", "rebounds": "reb",
         "asistencias": "ast", "assists": "ast", "triples": "tpm", "3pm": "tpm",
         "threes": "tpm", "pts+reb+ast": "pra"}
PESO_TEMPORADA = 0.65
PESO_MIN_RECIENTES = 0.5
PESO_RIVAL = 0.5
MIN_JUEGOS = 5
K_DESV = {"pts": 1.30, "reb": 1.10, "ast": 1.10, "tpm": 1.00, "pra": 1.30}
SESGO = {k: 0.0 for k in MERCADOS}
Z_CUANTILES: dict[str, list[float]] = {}   # stat -> percentiles 0..100 de z


def cargar_calibracion():
    import json, os
    if os.path.exists(modelo.CALIBRACION):
        with open(modelo.CALIBRACION, encoding="utf-8") as f:
            cal = json.load(f).get("PROPS", {})
        K_DESV.update(cal.get("K_DESV", {}))
        SESGO.update(cal.get("SESGO", {}))
        Z_CUANTILES.update(cal.get("Z_CUANTILES", {}))


cargar_calibracion()


def valor(fila: dict, stat: str) -> float:
    if stat == "pra":
        return fila["pts"] + fila["reb"] + fila["ast"]
    return fila[stat]


# --------------------------------------------------------------------------- #
# Estado acumulado de la temporada
# --------------------------------------------------------------------------- #
class Temporada:
    """Acumula logs por jugador y lo permitido por cada defensa, partido a partido."""

    def __init__(self):
        self.logs: dict[str, list[dict]] = defaultdict(list)       # jugador -> juegos
        self.permitido: dict[str, list[dict]] = defaultdict(list)  # equipo -> totales rivales
        self.liga: list[dict] = []                                 # totales por equipo-juego

    def agregar(self, juego: dict):
        ids = {juego["local"]["id"], juego["visita"]["id"]}
        totales: dict[str, dict] = defaultdict(lambda: {k: 0.0 for k in MERCADOS})
        for f in juego["box"]:
            rival = next(iter(ids - {f["team_id"]}), None)
            self.logs[f["jugador"]].append({**f, "rival": rival, "dt": juego["dt"]})
            for k in MERCADOS:
                totales[f["team_id"]][k] += valor(f, k)
        for tid, tot in totales.items():
            rival = next(iter(ids - {tid}), None)
            if rival:
                self.permitido[rival].append(tot)
            self.liga.append(tot)


@dataclass
class Proyeccion:
    jugador: str
    equipo: str
    minutos: float
    juegos: int
    valores: dict  # stat -> proyección

    def desv(self, stat: str) -> float:
        return K_DESV[stat] * sqrt(max(self.valores[stat], 0.5))


def proyectar(temp: Temporada, jugador: str, rival_id: str | None) -> Proyeccion | None:
    logs = temp.logs.get(jugador, [])
    if len(logs) < MIN_JUEGOS:
        return None
    ult10, ult5 = logs[-10:], logs[-5:]
    minutos = (PESO_MIN_RECIENTES * mean(l["min"] for l in ult5)
               + (1 - PESO_MIN_RECIENTES) * mean(l["min"] for l in logs))
    min_tot, min_10 = sum(l["min"] for l in logs), sum(l["min"] for l in ult10)
    vals = {}
    for stat in MERCADOS:
        ritmo = (PESO_TEMPORADA * sum(valor(l, stat) for l in logs) / min_tot
                 + (1 - PESO_TEMPORADA) * sum(valor(l, stat) for l in ult10) / min_10)
        factor = 1.0
        perm = temp.permitido.get(rival_id or "", [])
        if len(perm) >= MIN_JUEGOS and temp.liga:
            media = mean(t[stat] for t in temp.liga)
            if media > 0:
                factor = 1 + PESO_RIVAL * (mean(t[stat] for t in perm) / media - 1)
        vals[stat] = max(0.0, ritmo * minutos * factor - SESGO[stat])
    return Proyeccion(jugador, logs[-1]["team_id"], minutos, len(logs), vals)


# --------------------------------------------------------------------------- #
# Probabilidades contra una línea
# --------------------------------------------------------------------------- #
def _cdf(proy: Proyeccion, stat: str, x: float) -> float:
    """P(valor real <= x)."""
    mu = proy.valores[stat]
    q = Z_CUANTILES.get(stat)
    if not q:
        return modelo.phi((x - mu) / proy.desv(stat))
    z = (x - mu) / sqrt(max(mu, 0.5))
    if z <= q[0]:
        return 0.005
    if z >= q[-1]:
        return 0.995
    for i in range(1, len(q)):
        if z <= q[i]:
            tramo = q[i] - q[i - 1]
            frac = (z - q[i - 1]) / tramo if tramo > 0 else 1.0
            return (i - 1 + frac) / (len(q) - 1)
    return 0.995


def prob_over_under(proy: Proyeccion, stat: str, linea: float) -> tuple[float, float]:
    """P(over), P(under). Con línea entera el empate (push) queda fuera de ambas.
    Las stats son enteras: 'over 24.5' = real >= 25, así que se evalúa en 24.5 (punto medio)."""
    if float(linea).is_integer():
        return 1 - _cdf(proy, stat, linea + 0.5), _cdf(proy, stat, linea - 0.5)
    p = 1 - _cdf(proy, stat, linea)
    return p, 1 - p


def leer_lineas(ruta: str) -> list[dict]:
    """CSV con columnas: jugador,mercado,linea,over,under (momios americanos)."""
    filas = []
    with open(ruta, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            mercado = r["mercado"].strip().lower()
            mercado = ALIAS.get(mercado, mercado)
            if mercado not in MERCADOS:
                raise ValueError(f"Mercado desconocido: {r['mercado']} (usa pts, reb, ast, tpm, pra)")
            filas.append({"jugador": r["jugador"].strip(), "mercado": mercado,
                          "linea": float(r["linea"]),
                          "over": float(r.get("over") or -110),
                          "under": float(r.get("under") or -110)})
    return filas


# --------------------------------------------------------------------------- #
# Backtest
# --------------------------------------------------------------------------- #
def backtest(juegos: list[dict]) -> dict:
    temp = Temporada()
    res = {k: [] for k in MERCADOS}       # (proyección, real, ingenuo)
    for j in juegos:
        ids = {j["local"]["id"], j["visita"]["id"]}
        for f in j["box"]:
            rival = next(iter(ids - {f["team_id"]}), None)
            p = proyectar(temp, f["jugador"], rival)
            if p is None or p.minutos < 10:
                continue
            logs = temp.logs[f["jugador"]]
            for k in MERCADOS:
                ingenuo = mean(valor(l, k) for l in logs)
                res[k].append((p.valores[k], valor(f, k), ingenuo))
        temp.agregar(j)

    out = {}
    for k, filas in res.items():
        if not filas:
            continue
        out[k] = {
            "n": len(filas),
            "mae": mean(abs(p - y) for p, y, _ in filas),
            "mae_promedio_simple": mean(abs(n - y) for _, y, n in filas),
            "sesgo": mean(p - y for p, y, _ in filas),
            # K tal que (real - proy)^2 ≈ K^2 * proy
            "k": sqrt(mean((y - p) ** 2 for p, y, _ in filas) / mean(max(p, 0.5) for p, _, _ in filas)),
            "pct_sobre_proyeccion": mean(y > p for p, y, _ in filas),
            "z_cuantiles": _percentiles(sorted((y - p) / sqrt(max(p, 0.5)) for p, y, _ in filas)),
        }
    return out


def _percentiles(orden: list[float]) -> list[float]:
    n = len(orden)
    return [round(orden[min(n - 1, round(i / 100 * (n - 1)))], 4) for i in range(101)]


def calibracion(res: dict) -> dict:
    return {"PROPS": {
        "K_DESV": {k: round(v["k"], 3) for k, v in res.items()},
        "SESGO": {k: round(SESGO[k] + v["sesgo"], 3) for k, v in res.items()},
        "Z_CUANTILES": {k: v["z_cuantiles"] for k, v in res.items()},
        "partidos_jugador": next(iter(res.values()))["n"] if res else 0,
    }}

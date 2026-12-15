"""Datos compartidos para analizar la jornada: temporada, lesiones y stats de jugadores."""

from __future__ import annotations

import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime
from statistics import mean

from nba import backtest, espn


@dataclass
class Jornada:
    fecha: date
    partidos: list[dict]
    temporada: list[dict]                       # juegos terminados (con box)
    historial: dict[str, list[dict]]            # team_id -> juegos {fecha, local, pf, pc}
    media_liga: float
    lesiones: dict[str, list[dict]] = field(default_factory=dict)  # nombre equipo -> bajas
    jugadores: dict[str, dict] = field(default_factory=dict)       # team_id -> stats jugadores


def hora(iso: str) -> datetime:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return espn.ahora_utc()


def cargar(fecha: date, con_lesiones: bool = True, log=None) -> Jornada:
    log = log or (lambda s: print(s, file=sys.stderr))
    partidos = espn.partidos_del_dia(fecha)
    temporada = backtest.cargar_temporada(fecha, log=log)
    historial: dict[str, list[dict]] = defaultdict(list)
    for j in temporada:
        pl, pv = j["local"]["puntos"], j["visita"]["puntos"]
        historial[j["local"]["id"]].append({"fecha": j["dt"], "local": True, "pf": pl, "pc": pv})
        historial[j["visita"]["id"]].append({"fecha": j["dt"], "local": False, "pf": pv, "pc": pl})
    pts = [g["pf"] for js in historial.values() for g in js]
    jornada = Jornada(fecha, partidos, temporada, historial, mean(pts) if pts else 114.0)

    if con_lesiones and partidos:
        jornada.lesiones = espn.lesiones()
        ids = {p[l]["id"] for p in partidos for l in ("local", "visita")}

        def stats(tid):
            try:
                return tid, espn.estadisticas_jugadores(tid)
            except RuntimeError:
                return tid, {}
        with ThreadPoolExecutor(max_workers=8) as ex:
            jornada.jugadores = dict(ex.map(stats, ids))
    return jornada

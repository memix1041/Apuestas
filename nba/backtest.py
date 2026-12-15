"""Prueba histórica del modelo con los partidos ya jugados de la temporada.

Para cada partido se calcula la predicción usando SOLO los juegos anteriores a esa
fecha y se compara con el resultado real y con la línea de cierre del mercado.
(Las lesiones no entran: ESPN no guarda el reporte histórico.)
"""

from __future__ import annotations

import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from math import sqrt
from statistics import mean

from nba import espn, modelo

MIN_JUEGOS = 5


@dataclass
class Registro:
    fecha: date
    partido: str
    real_margen: float
    real_total: float
    mod_margen: float
    mod_total: float
    mer_margen: float | None
    mer_total: float | None
    momios: dict


def cargar_temporada(hoy: date, log=print) -> list[dict]:
    """Partidos terminados de temporada regular antes de `hoy`, en orden, con
    `momios` (cierre) y `box` (líneas por jugador). Usa la caché en .cache/."""
    fechas = espn.calendario_temporada(hoy)
    log(f"Descargando {len(fechas)} fechas de partidos...")
    with ThreadPoolExecutor(max_workers=8) as ex:
        por_fecha = list(ex.map(espn.partidos_de_fecha_cache, fechas))
    juegos = [p for lista in por_fecha for p in lista
              if p["terminado"] and p.get("temporada_tipo") in (2, None)
              and p["local"]["puntos"] is not None and p["visita"]["puntos"] is not None]
    juegos.sort(key=lambda p: p["fecha"])
    log(f"{len(juegos)} partidos terminados. Descargando momios y box scores...")

    def detalle(p):
        try:
            r = espn.resumen_partido(p["id"])
        except RuntimeError:
            return {}, []
        return espn.parse_momios(r.get("pickcenter") or []), espn.parse_boxscore(r)
    with ThreadPoolExecutor(max_workers=8) as ex:
        detalles = list(ex.map(detalle, juegos))
    for p, (m, box) in zip(juegos, detalles):
        p["momios"], p["box"] = m, box
        p["dt"] = datetime.fromisoformat(p["fecha"].replace("Z", "+00:00"))
    return juegos


def recolectar(juegos: list[dict]) -> list[Registro]:
    historial: dict[str, list[dict]] = defaultdict(list)
    puntos_liga: list[float] = []
    registros = []
    for p in juegos:
        m, f = p["momios"], p["dt"]
        il, iv = p["local"]["id"], p["visita"]["id"]
        pl, pv = p["local"]["puntos"], p["visita"]["puntos"]
        if len(historial[il]) >= MIN_JUEGOS and len(historial[iv]) >= MIN_JUEGOS:
            loc = modelo.perfil_equipo(p["local"]["nombre"], historial[il], f)
            vis = modelo.perfil_equipo(p["visita"]["nombre"], historial[iv], f)
            registros.append(Registro(
                fecha=f.date(), partido=f'{p["visita"]["abrev"]}@{p["local"]["abrev"]}',
                real_margen=pl - pv, real_total=pl + pv,
                mod_margen=modelo.margen_modelo(loc, vis),
                mod_total=modelo.total_modelo(loc, vis, mean(puntos_liga)),
                mer_margen=modelo.margen_mercado(m), mer_total=m.get("total"), momios=m))
        historial[il].append({"fecha": f, "local": True, "pf": pl, "pc": pv})
        historial[iv].append({"fecha": f, "local": False, "pf": pv, "pc": pl})
        puntos_liga += [pl, pv]
    return registros


# --------------------------------------------------------------------------- #
# Métricas
# --------------------------------------------------------------------------- #
def _peso_optimo(real, mod, mer) -> float:
    """w que minimiza el error de  w*modelo + (1-w)*mercado  (acotado a [0, 1])."""
    num = sum((y - k) * (o - k) for y, o, k in zip(real, mod, mer))
    den = sum((o - k) ** 2 for o, k in zip(mod, mer))
    return min(1.0, max(0.0, num / den)) if den else 0.0


def _rmse(errores) -> float:
    return sqrt(mean(e * e for e in errores))


def _record_contra_linea(real, mod, mer, umbral):
    """Apuesta al lado que prefiere el modelo cuando difiere del mercado en >= umbral."""
    g = p = 0
    for y, o, k in zip(real, mod, mer):
        dif = o - k
        if abs(dif) < umbral or y == k:
            continue
        if (y - k) * dif > 0:
            g += 1
        else:
            p += 1
    return g, p


def resumen(regs: list[Registro]) -> dict:
    res = {"partidos": len(regs)}
    # Margen
    con_sp = [r for r in regs if r.mer_margen is not None]
    real = [r.real_margen for r in con_sp]
    mod = [r.mod_margen for r in con_sp]
    mer = [r.mer_margen for r in con_sp]
    res["margen"] = {
        "partidos_con_linea": len(con_sp),
        "mae_modelo": mean(abs(y - o) for y, o in zip(real, mod)),
        "mae_mercado": mean(abs(y - k) for y, k in zip(real, mer)),
        "aciertos_ganador_modelo": mean((y > 0) == (o > 0) for y, o in zip(real, mod)),
        "aciertos_ganador_mercado": mean((y > 0) == (k > 0) for y, k in zip(real, mer)),
    }
    w = _peso_optimo(real, mod, mer)
    res["margen"]["peso_optimo_modelo"] = w
    res["margen"]["sesgo_modelo"] = mean(o - y for y, o in zip(real, mod))
    res["margen"]["desv_residual"] = _rmse([y - (w * o + (1 - w) * k)
                                            for y, o, k in zip(real, mod, mer)])
    res["margen"]["contra_spread"] = {
        f">= {u} pts": _record_contra_linea(real, mod, mer, u) for u in (0, 2, 4, 6)}

    # Total
    con_t = [r for r in regs if r.mer_total is not None and r.mod_total == r.mod_total]
    real = [r.real_total for r in con_t]
    mod = [r.mod_total for r in con_t]
    mer = [r.mer_total for r in con_t]
    wt = _peso_optimo(real, mod, mer)
    res["total"] = {
        "partidos_con_linea": len(con_t),
        "mae_modelo": mean(abs(y - o) for y, o in zip(real, mod)),
        "mae_mercado": mean(abs(y - k) for y, k in zip(real, mer)),
        "peso_optimo_modelo": wt,
        "sesgo_modelo": mean(o - y for y, o in zip(real, mod)),
        "desv_residual": _rmse([y - (wt * o + (1 - wt) * k) for y, o, k in zip(real, mod, mer)]),
        "over_under": {f">= {u} pts": _record_contra_linea(real, mod, mer, u)
                       for u in (0, 3, 6, 9)},
    }
    return res


def guardar_calibracion(res: dict, extra: dict | None = None) -> dict:
    """Escribe nba/calibracion.json. Los sesgos se corrigen sobre los valores actuales."""
    cal = {
        "VENTAJA_LOCAL": round(modelo.VENTAJA_LOCAL - res["margen"]["sesgo_modelo"], 2),
        "AJUSTE_TOTAL": round(modelo.AJUSTE_TOTAL - res["total"]["sesgo_modelo"], 2),
        "W_MARGEN": round(res["margen"]["peso_optimo_modelo"], 3),
        "W_TOTAL": round(res["total"]["peso_optimo_modelo"], 3),
        "DESV_MARGEN": round(res["margen"]["desv_residual"], 2),
        "DESV_TOTAL": round(res["total"]["desv_residual"], 2),
        "partidos": res["partidos"],
        "generado": date.today().isoformat(),
        **(extra or {}),
    }
    with open(modelo.CALIBRACION, "w", encoding="utf-8") as f:
        json.dump(cal, f, indent=2)
    return cal

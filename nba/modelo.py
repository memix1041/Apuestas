"""Modelo sencillo de rating neto + conversión a probabilidades y valor esperado.

Idea:
  * Rating de cada equipo = diferencial de puntos por juego (temporada y últimos 10),
    regresado a la media según los juegos jugados.
  * Margen esperado (local - visita) = rating_local - rating_visita + ventaja de local
    + ajustes de descanso (back-to-back).
  * El margen real se distribuye ~ Normal(margen esperado, 12 pts); el total ~ Normal(total, 18).
  * Se compara contra los momios del mercado (sin vig) para buscar valor.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from math import erf, sqrt
from statistics import mean

VENTAJA_LOCAL = 2.3        # puntos
PENAL_B2B = 1.8            # puntos que pierde un equipo jugando back-to-back
BONO_DESCANSO = 0.5        # 3+ días de descanso
DESV_MARGEN = 12.0         # desviación típica del margen final NBA
DESV_TOTAL = 18.0          # desviación típica del total de puntos
REGRESION_JUEGOS = 10      # juegos "fantasma" en la media para regresar el rating
PESO_RECIENTE = 0.35       # peso de los últimos 10 juegos frente a la temporada
MIN_EV = 0.03              # EV mínimo (3 %) para marcar una apuesta como "valor"
PRECIO_DEFAULT = -110.0    # precio asumido en spreads/totales si no viene


def phi(x: float) -> float:
    return 0.5 * (1 + erf(x / sqrt(2)))


# --------------------------------------------------------------------------- #
# Momios
# --------------------------------------------------------------------------- #
def americano_a_decimal(a: float) -> float:
    return 1 + (a / 100 if a > 0 else 100 / -a)


def prob_implicita(a: float) -> float:
    return 1 / americano_a_decimal(a)


def sin_vig(a1: float, a2: float) -> tuple[float, float]:
    p1, p2 = prob_implicita(a1), prob_implicita(a2)
    return p1 / (p1 + p2), p2 / (p1 + p2)


def valor_esperado(p: float, americano: float) -> float:
    """EV por unidad apostada."""
    return p * (americano_a_decimal(americano) - 1) - (1 - p)


def kelly(p: float, americano: float, fraccion: float = 0.25) -> float:
    b = americano_a_decimal(americano) - 1
    f = (b * p - (1 - p)) / b
    return max(0.0, f * fraccion)


def prob_a_americano(p: float) -> float:
    if p <= 0 or p >= 1:
        return float("nan")
    return -100 * p / (1 - p) if p >= 0.5 else 100 * (1 - p) / p


# --------------------------------------------------------------------------- #
# Perfil de equipo
# --------------------------------------------------------------------------- #
@dataclass
class Perfil:
    nombre: str
    juegos: int
    ppg: float
    oppg: float
    neto: float
    neto_ult10: float
    neto_local: float
    neto_visita: float
    racha_ult10: str
    dias_descanso: int | None
    rating: float = field(default=0.0)

    @property
    def back_to_back(self) -> bool:
        return self.dias_descanso == 1


def perfil_equipo(nombre: str, juegos: list[dict], fecha_partido: datetime) -> Perfil:
    if not juegos:
        return Perfil(nombre, 0, 0, 0, 0, 0, 0, 0, "-", None, 0.0)
    difs = [j["pf"] - j["pc"] for j in juegos]
    ult = juegos[-10:]
    difs_ult = [j["pf"] - j["pc"] for j in ult]
    loc = [j["pf"] - j["pc"] for j in juegos if j["local"]]
    vis = [j["pf"] - j["pc"] for j in juegos if not j["local"]]
    g = sum(1 for d in difs_ult if d > 0)
    dias = (fecha_partido.date() - juegos[-1]["fecha"].date()).days

    n = len(juegos)
    neto, neto_ult = mean(difs), mean(difs_ult)
    mezcla = (1 - PESO_RECIENTE) * neto + PESO_RECIENTE * neto_ult
    rating = mezcla * n / (n + REGRESION_JUEGOS)

    return Perfil(
        nombre=nombre, juegos=n,
        ppg=mean(j["pf"] for j in juegos), oppg=mean(j["pc"] for j in juegos),
        neto=neto, neto_ult10=neto_ult,
        neto_local=mean(loc) if loc else neto, neto_visita=mean(vis) if vis else neto,
        racha_ult10=f"{g}-{len(ult) - g}", dias_descanso=dias, rating=rating,
    )


def ajuste_descanso(p: Perfil) -> float:
    if p.dias_descanso is None:
        return 0.0
    if p.dias_descanso <= 1:
        return -PENAL_B2B
    if p.dias_descanso >= 3:
        return BONO_DESCANSO
    return 0.0


# --------------------------------------------------------------------------- #
# Análisis de un partido
# --------------------------------------------------------------------------- #
@dataclass
class Apuesta:
    mercado: str
    seleccion: str
    momio: float
    prob_modelo: float
    prob_mercado: float | None
    ev: float
    kelly: float

    @property
    def es_valor(self) -> bool:
        return self.ev >= MIN_EV


def analizar(local: Perfil, visita: Perfil, momios: dict, media_liga_ppg: float) -> dict:
    margen = (local.rating - visita.rating + VENTAJA_LOCAL
              + ajuste_descanso(local) - ajuste_descanso(visita))
    p_local = phi(margen / DESV_MARGEN)

    # Proyección de puntos: ataque propio + defensa rival - media de liga
    if local.juegos and visita.juegos:
        pts_local = local.ppg + visita.oppg - media_liga_ppg
        pts_visita = visita.ppg + local.oppg - media_liga_ppg
        # Reparte el margen del modelo alrededor del total proyectado
        total = pts_local + pts_visita
        pts_local, pts_visita = total / 2 + margen / 2, total / 2 - margen / 2
    else:
        pts_local = pts_visita = total = float("nan")

    apuestas: list[Apuesta] = []

    # Moneyline
    ml_l, ml_v = momios.get("ml_local"), momios.get("ml_visita")
    if ml_l is not None and ml_v is not None:
        pm_l, pm_v = sin_vig(ml_l, ml_v)
        apuestas.append(Apuesta("Moneyline", local.nombre, ml_l, p_local, pm_l,
                                valor_esperado(p_local, ml_l), kelly(p_local, ml_l)))
        apuestas.append(Apuesta("Moneyline", visita.nombre, ml_v, 1 - p_local, pm_v,
                                valor_esperado(1 - p_local, ml_v), kelly(1 - p_local, ml_v)))

    # Spread (línea desde la perspectiva del local, p. ej. -5.5)
    sp = momios.get("spread_local")
    if sp is not None:
        p_cubre_local = phi((margen + sp) / DESV_MARGEN)
        pr_l = momios.get("precio_spread_local") or PRECIO_DEFAULT
        pr_v = momios.get("precio_spread_visita") or PRECIO_DEFAULT
        apuestas.append(Apuesta("Spread", f"{local.nombre} {sp:+g}", pr_l, p_cubre_local,
                                sin_vig(pr_l, pr_v)[0],
                                valor_esperado(p_cubre_local, pr_l), kelly(p_cubre_local, pr_l)))
        apuestas.append(Apuesta("Spread", f"{visita.nombre} {-sp:+g}", pr_v, 1 - p_cubre_local,
                                sin_vig(pr_l, pr_v)[1],
                                valor_esperado(1 - p_cubre_local, pr_v),
                                kelly(1 - p_cubre_local, pr_v)))

    # Total
    linea = momios.get("total")
    if linea is not None and total == total:  # total no es NaN
        p_over = 1 - phi((linea - total) / DESV_TOTAL)
        pr_o = momios.get("precio_over") or PRECIO_DEFAULT
        pr_u = momios.get("precio_under") or PRECIO_DEFAULT
        po, pu = sin_vig(pr_o, pr_u)
        apuestas.append(Apuesta("Total", f"Over {linea:g}", pr_o, p_over, po,
                                valor_esperado(p_over, pr_o), kelly(p_over, pr_o)))
        apuestas.append(Apuesta("Total", f"Under {linea:g}", pr_u, 1 - p_over, pu,
                                valor_esperado(1 - p_over, pr_u), kelly(1 - p_over, pr_u)))

    return {
        "margen_local": margen,
        "prob_local": p_local,
        "prob_visita": 1 - p_local,
        "ml_justo_local": prob_a_americano(p_local),
        "ml_justo_visita": prob_a_americano(1 - p_local),
        "pts_local": pts_local,
        "pts_visita": pts_visita,
        "total": total,
        "apuestas": apuestas,
    }

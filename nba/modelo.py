"""Modelo sencillo de rating neto + conversión a probabilidades y valor esperado.

Idea:
  * Rating de cada equipo = diferencial de puntos por juego (temporada y últimos 10),
    regresado a la media según los juegos jugados.
  * Margen esperado (local - visita) = rating_local - rating_visita + ventaja de local
    + ajustes de descanso (back-to-back).
  * Lesiones: cada baja resta su "impacto" (Game Score por encima de un suplente),
    ponderado por la probabilidad de que no juegue y por cuántos juegos sí jugó
    (si ya faltó casi toda la temporada, el rating del equipo ya lo refleja).
  * El margen y el total del modelo se MEZCLAN con los del mercado (W_MARGEN, W_TOTAL),
    porque el mercado es mucho más preciso que un modelo simple. Los pesos y las
    desviaciones salen de `python3 backtest_nba.py`.
  * El margen real se distribuye ~ Normal(margen, DESV_MARGEN); el total ~ Normal(total, DESV_TOTAL).
  * Se compara contra los momios del mercado (sin vig) para buscar valor.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from math import erf, sqrt
from statistics import NormalDist, mean

VENTAJA_LOCAL = 2.3        # puntos
PENAL_B2B = 1.8            # puntos que pierde un equipo jugando back-to-back
BONO_DESCANSO = 0.5        # 3+ días de descanso
DESV_MARGEN = 12.0         # desviación típica del margen final NBA
DESV_TOTAL = 18.0          # desviación típica del total de puntos
REGRESION_JUEGOS = 10      # juegos "fantasma" en la media para regresar el rating
PESO_RECIENTE = 0.35       # peso de los últimos 10 juegos frente a la temporada
MIN_EV = 0.03              # EV mínimo (3 %) para marcar una apuesta como "valor"
PRECIO_DEFAULT = -110.0    # precio asumido en spreads/totales si no viene

# Mezcla con el mercado (0 = solo mercado, 1 = solo modelo)
W_MARGEN = 0.30
W_TOTAL = 0.30
AJUSTE_TOTAL = 0.0         # corrección del sesgo del total del modelo

# Lesiones
K_IMPACTO = 0.30           # puntos de margen por punto de Game Score sobre reemplazo
REEMPLAZO_GMSC_MIN = 0.22  # Game Score por minuto de un suplente
PESO_ESTADO = {"out": 1.0, "doubtful": 0.8, "questionable": 0.5,
               "day-to-day": 0.4, "probable": 0.1}
PARTE_OFENSIVA = 0.5       # fracción del impacto que se pierde en puntos anotados

# Si existe nba/calibracion.json (lo escribe backtest_nba.py), sus valores mandan.
CALIBRACION = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calibracion.json")
if os.path.exists(CALIBRACION):
    with open(CALIBRACION, encoding="utf-8") as _f:
        _cal = json.load(_f)
    VENTAJA_LOCAL = _cal.get("VENTAJA_LOCAL", VENTAJA_LOCAL)
    AJUSTE_TOTAL = _cal.get("AJUSTE_TOTAL", AJUSTE_TOTAL)
    W_MARGEN = _cal.get("W_MARGEN", W_MARGEN)
    W_TOTAL = _cal.get("W_TOTAL", W_TOTAL)
    DESV_MARGEN = _cal.get("DESV_MARGEN", DESV_MARGEN)
    DESV_TOTAL = _cal.get("DESV_TOTAL", DESV_TOTAL)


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


def margen_desde_prob(p: float) -> float:
    p = min(max(p, 0.01), 0.99)
    return DESV_MARGEN * NormalDist().inv_cdf(p)


# --------------------------------------------------------------------------- #
# Lesiones
# --------------------------------------------------------------------------- #
def game_score(st: dict) -> float:
    """Game Score de Hollinger por juego."""
    g = st.get
    return (g("pts", 0) + 0.4 * g("fgm", 0) - 0.7 * g("fga", 0)
            - 0.4 * (g("fta", 0) - g("ftm", 0)) + 0.7 * g("oreb", 0) + 0.3 * g("dreb", 0)
            + g("stl", 0) + 0.7 * g("ast", 0) + 0.7 * g("blk", 0) - 0.4 * g("pf", 0)
            - g("tov", 0))


def impacto_jugador(st: dict) -> float:
    """Puntos de margen que aporta el jugador frente a un suplente, por partido."""
    return max(0.0, game_score(st) - REEMPLAZO_GMSC_MIN * st.get("min", 0)) * K_IMPACTO


def peso_estado(estado: str) -> float:
    return PESO_ESTADO.get((estado or "").strip().lower(), 0.5)


def ajuste_lesiones(lesionados: list[dict], stats: dict[str, dict],
                    juegos_equipo: int) -> tuple[float, list[str]]:
    """Puntos que pierde el equipo por sus bajas y detalle legible."""
    total, detalle = 0.0, []
    for l in lesionados:
        st = stats.get(l["jugador"])
        if not st:
            continue
        imp = impacto_jugador(st)
        presencia = min(1.0, st.get("gp", 0) / juegos_equipo) if juegos_equipo else 1.0
        pts = imp * presencia * peso_estado(l["estado"])
        if pts >= 0.1:
            total += pts
            detalle.append(f'{l["jugador"]} ({l["estado"]}, -{pts:.1f})')
    return total, detalle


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


def margen_modelo(local: Perfil, visita: Perfil, les_local: float = 0.0,
                  les_visita: float = 0.0) -> float:
    return (local.rating - visita.rating + VENTAJA_LOCAL
            + ajuste_descanso(local) - ajuste_descanso(visita) - les_local + les_visita)


def total_modelo(local: Perfil, visita: Perfil, media_liga_ppg: float,
                 les_local: float = 0.0, les_visita: float = 0.0) -> float:
    """Ataque propio + defensa rival - media de liga, menos la ofensiva perdida por lesiones."""
    if not (local.juegos and visita.juegos):
        return float("nan")
    return (local.ppg + visita.oppg + visita.ppg + local.oppg - 2 * media_liga_ppg
            + AJUSTE_TOTAL - PARTE_OFENSIVA * (les_local + les_visita))


def margen_mercado(momios: dict) -> float | None:
    if momios.get("spread_local") is not None:
        return -momios["spread_local"]
    if momios.get("ml_local") is not None and momios.get("ml_visita") is not None:
        return margen_desde_prob(sin_vig(momios["ml_local"], momios["ml_visita"])[0])
    return None


def analizar(local: Perfil, visita: Perfil, momios: dict, media_liga_ppg: float,
             les_local: float = 0.0, les_visita: float = 0.0) -> dict:
    m_modelo = margen_modelo(local, visita, les_local, les_visita)
    t_modelo = total_modelo(local, visita, media_liga_ppg, les_local, les_visita)
    m_mercado = margen_mercado(momios)
    t_mercado = momios.get("total")

    margen = m_modelo if m_mercado is None else W_MARGEN * m_modelo + (1 - W_MARGEN) * m_mercado
    total = t_modelo
    if t_mercado is not None and t_modelo == t_modelo:
        total = W_TOTAL * t_modelo + (1 - W_TOTAL) * t_mercado
    p_local = phi(margen / DESV_MARGEN)
    pts_local, pts_visita = total / 2 + margen / 2, total / 2 - margen / 2

    apuestas: list[Apuesta] = []

    # Moneyline
    ml_l, ml_v = momios.get("ml_local"), momios.get("ml_visita")
    if ml_l is not None and ml_v is not None:
        pm_l, pm_v = sin_vig(ml_l, ml_v)
        # Se mezcla con el precio del propio moneyline (no con el spread)
        p_ml = W_MARGEN * phi(m_modelo / DESV_MARGEN) + (1 - W_MARGEN) * pm_l
        apuestas.append(Apuesta("Moneyline", local.nombre, ml_l, p_ml, pm_l,
                                valor_esperado(p_ml, ml_l), kelly(p_ml, ml_l)))
        apuestas.append(Apuesta("Moneyline", visita.nombre, ml_v, 1 - p_ml, pm_v,
                                valor_esperado(1 - p_ml, ml_v), kelly(1 - p_ml, ml_v)))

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
        "margen_modelo": m_modelo,
        "margen_mercado": m_mercado,
        "total_modelo": t_modelo,
        "total_mercado": t_mercado,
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

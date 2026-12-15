#!/usr/bin/env python3
"""Mide qué tan bien predice el modelo los partidos ya jugados y lo calibra.

Uso:
    python backtest_nba.py              # muestra resultados
    python backtest_nba.py --guardar    # además escribe nba/calibracion.json
"""

import argparse
import sys
from datetime import date

from nba import backtest, props


def pct(g, p):
    return f"{g}-{p} ({g / (g + p):.1%})" if g + p else "-"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--guardar", action="store_true",
                    help="guarda pesos y desviaciones en nba/calibracion.json")
    args = ap.parse_args()

    juegos = backtest.cargar_temporada(date.today(), log=lambda s: print(s, file=sys.stderr))
    regs = backtest.recolectar(juegos)
    if not regs:
        print("No hay suficientes partidos para la prueba.")
        return 1
    r = backtest.resumen(regs)
    m, t = r["margen"], r["total"]
    print(f"\nPRUEBA HISTÓRICA — {r['partidos']} partidos (cada equipo con ≥{backtest.MIN_JUEGOS} juegos previos)")
    print("\nMARGEN (local - visita)")
    print(f"  Error medio  modelo {m['mae_modelo']:.2f} pts · mercado {m['mae_mercado']:.2f} pts")
    print(f"  Acierta ganador  modelo {m['aciertos_ganador_modelo']:.1%} · "
          f"mercado {m['aciertos_ganador_mercado']:.1%}")
    print(f"  Peso óptimo del modelo en la mezcla: {m['peso_optimo_modelo']:.0%} "
          f"(desv. residual {m['desv_residual']:.1f})")
    print("  Contra el spread, apostando donde el modelo difiere del mercado:")
    for k, (g, p) in m["contra_spread"].items():
        print(f"    diferencia {k:8} {pct(g, p)}")
    print("\nTOTAL DE PUNTOS")
    print(f"  Error medio  modelo {t['mae_modelo']:.2f} pts · mercado {t['mae_mercado']:.2f} pts")
    print(f"  Peso óptimo del modelo en la mezcla: {t['peso_optimo_modelo']:.0%} "
          f"(desv. residual {t['desv_residual']:.1f})")
    print("  Over/Under, apostando donde el modelo difiere del mercado:")
    for k, (g, p) in t["over_under"].items():
        print(f"    diferencia {k:8} {pct(g, p)}")
    print("\nPara ganar a momio -110 hace falta acertar más del 52.4 %.")

    rp = props.backtest(juegos)
    print(f"\nPROPS DE JUGADORES — {next(iter(rp.values()))['n']} actuaciones "
          f"(jugador con ≥{props.MIN_JUEGOS} juegos y ≥10 min proyectados)")
    print(f"  {'':12}{'Error modelo':>13}{'Error promedio':>16}{'Sesgo':>8}{'Supera proy.':>14}")
    for k, v in rp.items():
        print(f"  {props.MERCADOS[k]:12}{v['mae']:13.2f}{v['mae_promedio_simple']:16.2f}"
              f"{v['sesgo']:+8.2f}{v['pct_sobre_proyeccion']:14.1%}")
    print("  ('Supera proy.' < 50 % = distribución sesgada: los Over pegan menos de lo que parece)")

    if args.guardar:
        cal = backtest.guardar_calibracion(r, extra=props.calibracion(rp))
        resumen_cal = {k: v for k, v in cal.items() if k != "PROPS"}
        print(f"\nCalibración guardada en nba/calibracion.json: {resumen_cal}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

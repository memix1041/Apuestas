#!/usr/bin/env python3
"""Analiza los partidos de la NBA de hoy (o de la fecha indicada).

Uso:
    python analizar_nba.py                 # partidos de hoy
    python analizar_nba.py --fecha 2026-12-25
    python analizar_nba.py --json          # salida en JSON
    python analizar_nba.py --sin-lesiones  # no descarga lesiones ni stats de jugadores

Antes, conviene correr `python backtest_nba.py --guardar` para calibrar el modelo.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date

from nba import espn, modelo
from nba.hoy import cargar, hora


def fmt_momio(a) -> str:
    if a is None or (isinstance(a, float) and math.isnan(a)):
        return "-"
    return f"{a:+.0f}"


def fmt(x, signo=True) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "-"
    return f"{x:+.1f}" if signo else f"{x:.1f}"


def analizar_jornada(j):
    resultados = []
    for p in j.partidos:
        h = hora(p["fecha"])
        hist = {k: [g for g in j.historial.get(p[k]["id"], []) if g["fecha"] < h]
                for k in ("local", "visita")}
        loc = modelo.perfil_equipo(p["local"]["nombre"], hist["local"], h)
        vis = modelo.perfil_equipo(p["visita"]["nombre"], hist["visita"], h)
        les = {}
        for k, perf in (("local", loc), ("visita", vis)):
            bajas = j.lesiones.get(p[k]["nombre"], [])
            les[k] = modelo.ajuste_lesiones(bajas, j.jugadores.get(p[k]["id"], {}), perf.juegos)
        a = modelo.analizar(loc, vis, p["momios"], j.media_liga, les["local"][0], les["visita"][0])
        resultados.append((p, loc, vis, a, les))
    return resultados


def main() -> int:
    ap = argparse.ArgumentParser(description="Análisis de partidos NBA para apuestas")
    ap.add_argument("--fecha", help="YYYY-MM-DD (por defecto: hoy)")
    ap.add_argument("--json", action="store_true", help="imprime el resultado en JSON")
    ap.add_argument("--sin-lesiones", action="store_true")
    args = ap.parse_args()
    fecha = date.fromisoformat(args.fecha) if args.fecha else date.today()

    try:
        j = cargar(fecha, con_lesiones=not args.sin_lesiones)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    if not j.partidos:
        print(f"No hay partidos de NBA el {fecha:%d/%m/%Y}.")
        return 0
    resultados = analizar_jornada(j)

    if args.json:
        salida = []
        for p, loc, vis, a, les in resultados:
            salida.append({
                "partido": f'{p["visita"]["nombre"]} @ {p["local"]["nombre"]}',
                "fecha": p["fecha"], "estado": p["estado"], "momios": p["momios"],
                "local": vars(loc), "visita": vars(vis),
                "lesiones": {k: {"puntos": v[0], "detalle": v[1]} for k, v in les.items()},
                **{k: v for k, v in a.items() if k != "apuestas"},
                "apuestas": [vars(x) | {"es_valor": x.es_valor} for x in a["apuestas"]],
            })
        print(json.dumps(salida, indent=2, ensure_ascii=False, default=str))
        return 0

    imprimir_reporte(fecha, resultados, j.media_liga)
    return 0


def imprimir_reporte(fecha, resultados, media_liga):
    linea = "=" * 78
    print(linea)
    print(f" ANÁLISIS NBA — {fecha:%d/%m/%Y}  ({len(resultados)} partidos)   "
          f"media liga: {media_liga:.1f} pts/equipo")
    print(f" Peso del modelo frente al mercado: margen {modelo.W_MARGEN:.0%}, "
          f"total {modelo.W_TOTAL:.0%}  (calibrado con backtest_nba.py)")
    print(linea)

    valor_total, diferencias = [], []
    for p, loc, vis, a, les in resultados:
        hl = hora(p["fecha"]).astimezone()
        L, V = p["local"]["abrev"], p["visita"]["abrev"]
        print(f'\n{p["visita"]["nombre"]} ({p["visita"]["record"]})  @  '
              f'{p["local"]["nombre"]} ({p["local"]["record"]})')
        print(f'  {hl:%H:%M} hora local · {p["estado"]}')
        print(f"  {'':12}{'PPG':>7}{'OPPG':>7}{'Neto':>7}{'Ult10':>7}{'Racha':>7}{'Desc.':>7}{'Bajas':>7}")
        for et, perf, k in (("Visita " + V, vis, "visita"), ("Local " + L, loc, "local")):
            desc = "-" if perf.dias_descanso is None else (
                "B2B" if perf.back_to_back else f"{perf.dias_descanso}d")
            print(f"  {et:12}{perf.ppg:7.1f}{perf.oppg:7.1f}{perf.neto:+7.1f}"
                  f"{perf.neto_ult10:+7.1f}{perf.racha_ult10:>7}{desc:>7}{-les[k][0]:+7.1f}")

        mm, mk = a["margen_modelo"], a["margen_mercado"]
        tm, tk = a["total_modelo"], a["total_mercado"]
        print(f"  {'':12}{'Modelo':>9}{'Mercado':>9}{'Final':>9}")
        print(f"  {'Margen ' + L:12}{fmt(mm):>9}{fmt(mk):>9}{fmt(a['margen_local']):>9}")
        print(f"  {'Total':12}{fmt(tm, False):>9}{fmt(tk, False):>9}{fmt(a['total'], False):>9}")
        print(f'  Prob. {L} {a["prob_local"]:.0%} / {V} {a["prob_visita"]:.0%} · momio justo '
              f'{L} {fmt_momio(a["ml_justo_local"])} / {V} {fmt_momio(a["ml_justo_visita"])} · '
              f'marcador ~ {a["pts_visita"]:.0f}-{a["pts_local"]:.0f}')
        if mk is not None:
            diferencias.append((abs(mm - mk), f"{V}@{L}", "margen",
                                f"modelo {L} {fmt(mm)} vs mercado {fmt(mk)}"))
        if tk is not None and tm == tm:
            diferencias.append((abs(tm - tk), f"{V}@{L}", "total",
                                f"modelo {tm:.1f} vs mercado {tk:g}"))

        m = p["momios"]
        if m.get("casa") or m.get("ml_local") is not None:
            sp = f'{m["spread_local"]:+g}' if m.get("spread_local") is not None else "-"
            print(f'  Mercado ({m.get("casa") or "?"}): ML {L} {fmt_momio(m.get("ml_local"))} / '
                  f'{V} {fmt_momio(m.get("ml_visita"))} · spread {L} {sp} · total '
                  f'{m["total"] if m.get("total") is not None else "-"}')
        else:
            print("  Mercado: sin momios disponibles")
        for x in a["apuestas"]:
            marca = "  <-- VALOR" if x.es_valor else ""
            print(f"    {x.mercado:9} {x.seleccion:30} {fmt_momio(x.momio):>5}  "
                  f"prob {x.prob_modelo:5.1%}  mercado {x.prob_mercado:5.1%}  EV {x.ev:+6.1%}{marca}")
            if x.es_valor:
                valor_total.append((p, x))
        for k in ("visita", "local"):
            if les[k][1]:
                print(f'  Bajas {p[k]["abrev"]}: {", ".join(les[k][1])}')

    print("\n" + linea)
    print(f" APUESTAS CON VALOR (EV ≥ {modelo.MIN_EV:.0%})")
    print(linea)
    if not valor_total:
        print(" Ninguna. Con la calibración actual el modelo no mejora al mercado, así que no"
              "\n hay ventaja que explotar en estos mercados.")
    for p, x in sorted(valor_total, key=lambda t: -t[1].ev):
        print(f' {p["visita"]["abrev"]}@{p["local"]["abrev"]}  {x.mercado:9} {x.seleccion:30} '
              f"{fmt_momio(x.momio):>5}  EV {x.ev:+.1%}  stake (¼ Kelly) {x.kelly:.1%}")

    print("\n Mayores diferencias modelo vs mercado (solo referencia; en el backtest NO dieron ventaja):")
    for d, partido, tipo, txt in sorted(diferencias, reverse=True)[:5]:
        print(f"   {partido:10} {tipo:7} {txt}  (dif. {d:.1f})")
    print("\nApuesta con responsabilidad.")


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Analiza los partidos de la NBA de hoy (o de la fecha indicada).

Uso:
    python analizar_nba.py                 # partidos de hoy
    python analizar_nba.py --fecha 2026-12-25
    python analizar_nba.py --json          # salida en JSON
    python analizar_nba.py --sin-lesiones  # no descarga el reporte de lesiones
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from statistics import mean

from nba import espn
from nba.modelo import analizar, perfil_equipo, MIN_EV


def fmt_momio(a) -> str:
    if a is None or (isinstance(a, float) and math.isnan(a)):
        return "-"
    return f"{a:+.0f}"


def hora_partido(iso: str) -> datetime:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return espn.ahora_utc()


def main() -> int:
    ap = argparse.ArgumentParser(description="Análisis de partidos NBA para apuestas")
    ap.add_argument("--fecha", help="YYYY-MM-DD (por defecto: hoy)")
    ap.add_argument("--json", action="store_true", help="imprime el resultado en JSON")
    ap.add_argument("--sin-lesiones", action="store_true")
    args = ap.parse_args()

    fecha = date.fromisoformat(args.fecha) if args.fecha else date.today()

    try:
        partidos = espn.partidos_del_dia(fecha)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    if not partidos:
        print(f"No hay partidos de NBA el {fecha:%d/%m/%Y}.")
        return 0

    # Descarga el historial de todos los equipos que juegan hoy (en paralelo)
    equipos = {p[lado]["id"]: p for p in partidos for lado in ("local", "visita")}
    def descargar(tid):
        try:
            return tid, espn.juegos_del_equipo(tid, hora_partido(equipos[tid]["fecha"]))
        except RuntimeError as e:
            print(f"Aviso: {e}", file=sys.stderr)
            return tid, []
    with ThreadPoolExecutor(max_workers=8) as ex:
        historial = dict(ex.map(descargar, equipos))

    todos_pts = [j["pf"] for js in historial.values() for j in js]
    media_liga = mean(todos_pts) if todos_pts else 114.0

    lesionados = {} if args.sin_lesiones else espn.lesiones()

    resultados = []
    for p in partidos:
        hora = hora_partido(p["fecha"])
        loc = perfil_equipo(p["local"]["nombre"], historial[p["local"]["id"]], hora)
        vis = perfil_equipo(p["visita"]["nombre"], historial[p["visita"]["id"]], hora)
        a = analizar(loc, vis, p["momios"], media_liga)
        resultados.append((p, loc, vis, a))

    if args.json:
        salida = []
        for p, loc, vis, a in resultados:
            salida.append({
                "partido": f'{p["visita"]["nombre"]} @ {p["local"]["nombre"]}',
                "fecha": p["fecha"], "estado": p["estado"], "momios": p["momios"],
                "local": vars(loc), "visita": vars(vis),
                **{k: v for k, v in a.items() if k != "apuestas"},
                "apuestas": [vars(x) | {"es_valor": x.es_valor} for x in a["apuestas"]],
            })
        print(json.dumps(salida, indent=2, ensure_ascii=False, default=str))
        return 0

    imprimir_reporte(fecha, resultados, lesionados, media_liga)
    return 0


def imprimir_reporte(fecha, resultados, lesionados, media_liga):
    linea = "=" * 78
    print(linea)
    print(f" ANÁLISIS NBA — {fecha:%d/%m/%Y}  ({len(resultados)} partidos)   "
          f"media liga: {media_liga:.1f} pts/equipo")
    print(linea)

    valor_total = []
    for p, loc, vis, a in resultados:
        hora_local = hora_partido(p["fecha"]).astimezone()
        print(f'\n{p["visita"]["nombre"]} ({p["visita"]["record"]})  @  '
              f'{p["local"]["nombre"]} ({p["local"]["record"]})')
        print(f'  {hora_local:%H:%M} hora local · {p["estado"]}')
        print(f"  {'':22}{'PPG':>7}{'OPPG':>7}{'Neto':>7}{'Ult10':>7}{'Racha':>7}{'Desc.':>7}")
        for et, perf in (("Visita", vis), ("Local", loc)):
            desc = "-" if perf.dias_descanso is None else (
                "B2B" if perf.back_to_back else f"{perf.dias_descanso}d")
            print(f"  {et + ' ' + p['visita' if et == 'Visita' else 'local']['abrev']:22}"
                  f"{perf.ppg:7.1f}{perf.oppg:7.1f}{perf.neto:+7.1f}{perf.neto_ult10:+7.1f}"
                  f"{perf.racha_ult10:>7}{desc:>7}")

        fav = p["local"] if a["margen_local"] >= 0 else p["visita"]
        print(f'  Modelo: {fav["abrev"]} por {abs(a["margen_local"]):.1f} · '
              f'Prob. {p["local"]["abrev"]} {a["prob_local"]:.0%} / '
              f'{p["visita"]["abrev"]} {a["prob_visita"]:.0%} · '
              f'Marcador ~ {a["pts_visita"]:.0f}-{a["pts_local"]:.0f} (total {a["total"]:.1f})')
        print(f'  Momio justo: {p["local"]["abrev"]} {fmt_momio(a["ml_justo_local"])} / '
              f'{p["visita"]["abrev"]} {fmt_momio(a["ml_justo_visita"])}')

        m = p["momios"]
        if m.get("casa") or m.get("ml_local") is not None:
            sp = f'{m["spread_local"]:+g}' if m.get("spread_local") is not None else "-"
            tot = f'{m["total"]:g}' if m.get("total") is not None else "-"
            print(f'  Mercado ({m.get("casa") or "?"}): ML {p["local"]["abrev"]} '
                  f'{fmt_momio(m.get("ml_local"))} / {p["visita"]["abrev"]} '
                  f'{fmt_momio(m.get("ml_visita"))} · Spread local {sp} · Total {tot}')
        else:
            print("  Mercado: sin momios disponibles")

        for x in a["apuestas"]:
            marca = ""
            if x.es_valor:
                marca = "  <-- VALOR" + (" (¿EV demasiado alto? revisa lesiones)"
                                         if x.ev > 0.15 else "")
            print(f"    {x.mercado:9} {x.seleccion:32} {fmt_momio(x.momio):>5}  "
                  f"modelo {x.prob_modelo:5.1%}  mercado {x.prob_mercado:5.1%}  "
                  f"EV {x.ev:+6.1%}{marca}")
            if x.es_valor:
                valor_total.append((p, x))

        for eq in (p["visita"], p["local"]):
            les = lesionados.get(eq["nombre"])
            if les:
                print(f'  Lesiones {eq["abrev"]}: {", ".join(les[:6])}'
                      + (" ..." if len(les) > 6 else ""))

    print("\n" + linea)
    print(f" APUESTAS CON VALOR (EV ≥ {MIN_EV:.0%})")
    print(linea)
    if not valor_total:
        print(" Ninguna apuesta supera el umbral hoy.")
    for p, x in sorted(valor_total, key=lambda t: -t[1].ev):
        print(f' {p["visita"]["abrev"]}@{p["local"]["abrev"]}  {x.mercado:9} '
              f"{x.seleccion:32} {fmt_momio(x.momio):>5}  EV {x.ev:+.1%}  "
              f"stake (¼ Kelly) {x.kelly:.1%} del bankroll")
    print("\nAviso: modelo estadístico simple. No considera lesiones en el cálculo;"
          " revísalas antes de apostar. Apuesta con responsabilidad.")


if __name__ == "__main__":
    sys.exit(main())

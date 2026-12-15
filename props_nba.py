#!/usr/bin/env python3
"""Proyecciones de props de jugadores para los partidos de hoy.

Uso:
    python props_nba.py                         # proyecciones de todos los partidos
    python props_nba.py --jugador doncic        # filtra por nombre
    python props_nba.py --lineas props.csv      # evalúa líneas de tu casa de apuestas

Formato de props.csv (momios americanos; si faltan se asume -110):
    jugador,mercado,linea,over,under
    Austin Reaves,pts,26.5,-115,-105
    Walker Kessler,reb,11.5,+100,-120
Mercados: pts, reb, ast, tpm (triples), pra (pts+reb+ast).
"""

from __future__ import annotations

import argparse
import sys
import unicodedata
from datetime import date

from nba import modelo, props
from nba.hoy import cargar, hora


def normalizar(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace(".", "").split())


def fmt_momio(a: float) -> str:
    return f"{a:+.0f}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Props de jugadores NBA")
    ap.add_argument("--fecha", help="YYYY-MM-DD (por defecto: hoy)")
    ap.add_argument("--jugador", help="filtra por nombre (parcial, sin acentos)")
    ap.add_argument("--lineas", help="CSV con líneas de props a evaluar")
    ap.add_argument("--min-minutos", type=float, default=15.0)
    args = ap.parse_args()
    fecha = date.fromisoformat(args.fecha) if args.fecha else date.today()

    j = cargar(fecha)
    if not j.partidos:
        print(f"No hay partidos de NBA el {fecha:%d/%m/%Y}.")
        return 0

    temp = props.Temporada()
    for juego in j.temporada:
        temp.agregar(juego)

    # Último partido de cada equipo, para saber qué jugadores siguen activos
    fechas_equipo: dict[str, list] = {}
    for tid, hist in j.historial.items():
        fechas_equipo[tid] = sorted(g["fecha"] for g in hist)

    proyecciones: dict[str, props.Proyeccion] = {}
    print("=" * 86)
    print(f" PROPS NBA — {fecha:%d/%m/%Y}   (proyección = valor esperado; "
          f"P50 = mediana, la mitad de las veces queda por debajo)")
    print("=" * 86)
    for p in j.partidos:
        print(f'\n{p["visita"]["nombre"]} @ {p["local"]["nombre"]}  '
              f'({hora(p["fecha"]).astimezone():%H:%M})')
        for lado, rival in (("visita", "local"), ("local", "visita")):
            tid = p[lado]["id"]
            bajas = {normalizar(b["jugador"]): b["estado"]
                     for b in j.lesiones.get(p[lado]["nombre"], [])}
            recientes = fechas_equipo.get(tid, [])[-5:]
            filas = []
            for nombre, logs in temp.logs.items():
                ult = logs[-1]
                if ult["team_id"] != tid or not recientes or ult["dt"] < recientes[0]:
                    continue
                estado = bajas.get(normalizar(nombre))
                if estado and estado.lower() == "out":
                    continue
                pr = props.proyectar(temp, nombre, p[rival]["id"])
                if pr is None or pr.minutos < args.min_minutos:
                    continue
                if args.jugador and normalizar(args.jugador) not in normalizar(nombre):
                    continue
                proyecciones[normalizar(nombre)] = pr
                filas.append((pr, estado))
            if not filas:
                continue
            print(f'  {p[lado]["abrev"]:5}{"Jugador":24}{"MIN":>5}{"PTS":>7}{"P50":>6}'
                  f'{"REB":>6}{"AST":>6}{"3PM":>6}{"PRA":>7}')
            for pr, estado in sorted(filas, key=lambda t: -t[0].valores["pts"]):
                v = pr.valores
                p50 = mediana(pr, "pts")
                nota = f"  ({estado})" if estado else ""
                print(f'  {"":5}{pr.jugador[:23]:24}{pr.minutos:5.0f}{v["pts"]:7.1f}{p50:6.1f}'
                      f'{v["reb"]:6.1f}{v["ast"]:6.1f}{v["tpm"]:6.1f}{v["pra"]:7.1f}{nota}')

    if args.lineas:
        evaluar_lineas(args.lineas, temp, j, proyecciones)
    print("\nNotas: no ajusta minutos extra cuando falta un compañero (salvo lo que ya se vea en"
          "\nlos últimos 5 juegos). ESPN no publica líneas de props: cárgalas con --lineas.")
    return 0


def mediana(pr: props.Proyeccion, stat: str) -> float:
    """Valor donde P(real <= x) = 50 %."""
    lo, hi = 0.0, pr.valores[stat] * 3 + 5
    for _ in range(40):
        mid = (lo + hi) / 2
        if props._cdf(pr, stat, mid) < 0.5:
            lo = mid
        else:
            hi = mid
    return lo


def evaluar_lineas(ruta, temp, j, proyecciones):
    try:
        lineas = props.leer_lineas(ruta)
    except (OSError, ValueError, KeyError) as e:
        print(f"\nError leyendo {ruta}: {e}", file=sys.stderr)
        return
    print("\n" + "=" * 86)
    print(f" EVALUACIÓN DE LÍNEAS ({ruta})")
    print("=" * 86)
    valor = []
    for l in lineas:
        pr = proyecciones.get(normalizar(l["jugador"]))
        if pr is None:
            # Puede estar filtrado por minutos o por --jugador: proyecta sin rival
            pr = next((props.proyectar(temp, n, None) for n in temp.logs
                       if normalizar(n) == normalizar(l["jugador"])), None)
        if pr is None:
            print(f'  {l["jugador"]}: no encontrado o con menos de {props.MIN_JUEGOS} juegos')
            continue
        po, pu = props.prob_over_under(pr, l["mercado"], l["linea"])
        nv_o, nv_u = modelo.sin_vig(l["over"], l["under"])
        for lado, prob, momio, pm in (("Over", po, l["over"], nv_o), ("Under", pu, l["under"], nv_u)):
            ev = modelo.valor_esperado(prob, momio)
            marca = "  <-- VALOR" if ev >= modelo.MIN_EV else ""
            print(f'  {l["jugador"][:22]:23}{props.MERCADOS[l["mercado"]]:12}{lado:6}{l["linea"]:6g}'
                  f'{fmt_momio(momio):>6}  proy {pr.valores[l["mercado"]]:5.1f}  '
                  f'prob {prob:5.1%}  mercado {pm:5.1%}  EV {ev:+6.1%}{marca}')
            if ev >= modelo.MIN_EV:
                valor.append((ev, l, lado, momio, modelo.kelly(prob, momio)))
    if valor:
        print("\n  Con valor:")
        for ev, l, lado, momio, k in sorted(valor, key=lambda t: -t[0]):
            print(f'   {l["jugador"]} {props.MERCADOS[l["mercado"]]} {lado} {l["linea"]:g} '
                  f'{fmt_momio(momio)}  EV {ev:+.1%}  stake (¼ Kelly) {k:.1%}')
    print("\n  Ojo: las proyecciones de props tampoco se han probado contra líneas reales"
          "\n  (no hay histórico público). Una casa suele fijar la línea cerca de la mediana (P50).")


if __name__ == "__main__":
    sys.exit(main())

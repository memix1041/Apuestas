"""Descarga de datos públicos de ESPN (sin API key)."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from datetime import date, datetime, timezone
from urllib.error import URLError, HTTPError

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
HEADERS = {"User-Agent": "Mozilla/5.0 (analizador-nba)"}


CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache")


def _get_cache(url: str, reducir=None) -> dict:
    """Como _get, pero guarda la respuesta en disco (para datos que ya no cambian).
    `reducir` permite guardar solo las partes que se usan."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    ruta = os.path.join(CACHE_DIR, hashlib.sha1(url.encode()).hexdigest() + ".json")
    if os.path.exists(ruta):
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    data = _get(url)
    if reducir:
        data = reducir(data)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return data


def _get(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (HTTPError, URLError) as exc:
        raise RuntimeError(f"No se pudo descargar {url}: {exc}") from exc


def _num(x):
    """Convierte valores de ESPN (str, dict con 'value', número) a float."""
    if x is None:
        return None
    if isinstance(x, dict):
        x = x.get("value", x.get("displayValue"))
    if str(x).strip().upper() in ("EVEN", "EV", "PK", "PICK"):
        return 100.0 if str(x).strip().upper().startswith("EV") else 0.0
    try:
        return float(str(x).replace("+", "").lstrip("ou"))
    except (TypeError, ValueError):
        return None


def _parse_fecha(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Partidos del día
# --------------------------------------------------------------------------- #
def partidos_del_dia(fecha: date) -> list[dict]:
    data = _get(f"{BASE}/scoreboard?dates={fecha:%Y%m%d}")
    return [p for p in (parse_evento(e) for e in data.get("events", [])) if p]


def parse_evento(evento: dict) -> dict | None:
    """Partido del scoreboard: equipos, récords, momios, estado y marcador si terminó."""
    comps = evento.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    local = visita = None
    for c in comp.get("competitors", []):
        equipo = c.get("team", {})
        info = {
            "id": str(equipo.get("id")),
            "puntos": _num(c.get("score")),
            "nombre": equipo.get("displayName", equipo.get("name", "?")),
            "abrev": equipo.get("abbreviation", "?"),
            "record": _record(c.get("records", []), ("overall", "total")),
        }
        if c.get("homeAway") == "home":
            local = info
        else:
            visita = info
    if not local or not visita:
        return None
    estado = comp.get("status", evento.get("status", {})).get("type", {})
    return {
        "id": evento.get("id"),
        "fecha": evento.get("date"),
        "estado": estado.get("shortDetail") or estado.get("description", ""),
        "terminado": bool(estado.get("completed")),
        "temporada_tipo": (evento.get("season") or {}).get("type"),
        "local": local,
        "visita": visita,
        "momios": parse_momios(comp.get("odds") or []),
    }


def _record(records: list, tipos: tuple) -> str:
    for r in records:
        if r.get("type") in tipos or r.get("name") in tipos:
            return r.get("summary", "")
    return ""


def parse_momios(odds: list) -> dict:
    """Extrae moneyline, spread (desde el local) y total. Soporta los dos formatos de ESPN."""
    m = {"casa": None, "ml_local": None, "ml_visita": None,
         "spread_local": None, "precio_spread_local": None, "precio_spread_visita": None,
         "total": None, "precio_over": None, "precio_under": None}
    if not odds:
        return m
    o = odds[0]
    m["casa"] = (o.get("provider") or {}).get("name")

    # Formato clásico
    m["total"] = _num(o.get("overUnder"))
    m["spread_local"] = _num(o.get("spread"))
    m["ml_local"] = _num((o.get("homeTeamOdds") or {}).get("moneyLine"))
    m["ml_visita"] = _num((o.get("awayTeamOdds") or {}).get("moneyLine"))
    m["precio_spread_local"] = _num((o.get("homeTeamOdds") or {}).get("spreadOdds"))
    m["precio_spread_visita"] = _num((o.get("awayTeamOdds") or {}).get("spreadOdds"))
    m["precio_over"] = _num(o.get("overOdds"))
    m["precio_under"] = _num(o.get("underOdds"))

    # Formato nuevo (moneyline / pointSpread / total con open/close)
    def cierre(d):
        d = d or {}
        return d.get("close") or d.get("current") or d.get("open") or {}

    ml = o.get("moneyline") or {}
    if m["ml_local"] is None:
        m["ml_local"] = _num(cierre(ml.get("home")).get("odds"))
    if m["ml_visita"] is None:
        m["ml_visita"] = _num(cierre(ml.get("away")).get("odds"))
    ps = o.get("pointSpread") or {}
    if m["spread_local"] is None:
        m["spread_local"] = _num(cierre(ps.get("home")).get("line"))
    if m["precio_spread_local"] is None:
        m["precio_spread_local"] = _num(cierre(ps.get("home")).get("odds"))
    if m["precio_spread_visita"] is None:
        m["precio_spread_visita"] = _num(cierre(ps.get("away")).get("odds"))
    tot = o.get("total") or {}
    if m["total"] is None:
        m["total"] = _num(cierre(tot.get("over")).get("line"))
    if m["precio_over"] is None:
        m["precio_over"] = _num(cierre(tot.get("over")).get("odds"))
    if m["precio_under"] is None:
        m["precio_under"] = _num(cierre(tot.get("under")).get("odds"))
    return m


def resumen_partido(event_id: str) -> dict:
    """Resumen de un partido YA TERMINADO (se guarda en caché)."""
    return _get_cache(f"{BASE}/summary?event={event_id}", reducir=lambda d: {
        "pickcenter": d.get("pickcenter"),
        "boxscore": {"players": (d.get("boxscore") or {}).get("players", [])}})


def momios_historicos(event_id: str) -> dict:
    """Momios de cierre de un partido (pickcenter del resumen del juego)."""
    return parse_momios(resumen_partido(event_id).get("pickcenter") or [])


def parse_boxscore(data: dict) -> list[dict]:
    """Líneas por jugador: {team_id, jugador, min, pts, reb, ast, tpm, stl, blk, tov}."""
    filas = []
    for eq in (data.get("boxscore") or {}).get("players", []):
        tid = str((eq.get("team") or {}).get("id"))
        for bloque in eq.get("statistics", []):
            claves = bloque.get("keys") or []
            for a in bloque.get("athletes", []):
                st = a.get("stats") or []
                if a.get("didNotPlay") or len(st) != len(claves):
                    continue
                d = dict(zip(claves, st))
                mins = _num(d.get("minutes"))
                if not mins:
                    continue
                tres = str(d.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "0-0"))
                filas.append({
                    "team_id": tid,
                    "jugador": (a.get("athlete") or {}).get("displayName", "?"),
                    "min": mins,
                    "pts": _num(d.get("points")) or 0.0,
                    "reb": _num(d.get("rebounds")) or 0.0,
                    "ast": _num(d.get("assists")) or 0.0,
                    "tpm": _num(tres.split("-")[0]) or 0.0,
                    "stl": _num(d.get("steals")) or 0.0,
                    "blk": _num(d.get("blocks")) or 0.0,
                    "tov": _num(d.get("turnovers")) or 0.0,
                })
    return filas


def calendario_temporada(hoy: date) -> list[date]:
    """Fechas con partidos de temporada regular anteriores a `hoy`."""
    data = _get(f"{BASE}/scoreboard?dates={hoy:%Y%m%d}")
    liga = (data.get("leagues") or [{}])[0]
    fechas = []
    for s in liga.get("calendar", []):
        d = _parse_fecha(s if isinstance(s, str) else s.get("startDate", ""))
        if d and d.date() < hoy:
            fechas.append(d.date())
    return fechas


def partidos_de_fecha_cache(fecha: date) -> list[dict]:
    """Partidos de una fecha pasada; solo se guardan en caché si ya terminaron todos."""
    url = f"{BASE}/scoreboard?dates={fecha:%Y%m%d}"
    ruta = os.path.join(CACHE_DIR, hashlib.sha1(url.encode()).hexdigest() + ".json")
    if os.path.exists(ruta):
        with open(ruta, encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = _get(url)
        partidos = [parse_evento(e) for e in data.get("events", [])]
        if all(p and p["terminado"] for p in partidos):
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump(data, f)
    return [p for p in (parse_evento(e) for e in data.get("events", [])) if p]


# --------------------------------------------------------------------------- #
# Jugadores
# --------------------------------------------------------------------------- #
def estadisticas_jugadores(team_id: str) -> dict[str, dict]:
    """Promedios por juego de la temporada: nombre -> {id, gp, min, pts, reb, ast, ...}."""
    data = _get(f"{BASE}/teams/{team_id}/athletes/statistics")
    return parse_estadisticas_jugadores(data)


def parse_estadisticas_jugadores(data: dict) -> dict[str, dict]:
    claves = {"gamesPlayed": "gp", "avgMinutes": "min", "avgPoints": "pts",
              "avgRebounds": "reb", "avgOffensiveRebounds": "oreb",
              "avgDefensiveRebounds": "dreb", "avgAssists": "ast", "avgSteals": "stl",
              "avgBlocks": "blk", "avgTurnovers": "tov", "avgFouls": "pf",
              "avgFieldGoalsMade": "fgm", "avgFieldGoalsAttempted": "fga",
              "avgFreeThrowsMade": "ftm", "avgFreeThrowsAttempted": "fta",
              "avgThreePointFieldGoalsMade": "tpm"}
    res = {}
    for grupo in data.get("results", []):
        for l in grupo.get("leaders", []):
            a = l.get("athlete", {})
            st = {}
            for cat in l.get("statistics", []):
                for x in cat.get("stats", []):
                    if x.get("name") in claves:
                        st[claves[x["name"]]] = _num(x.get("value")) or 0.0
            if a.get("displayName"):
                res[a["displayName"]] = {"id": a.get("id"), **st}
    return res


# --------------------------------------------------------------------------- #
# Lesiones
# --------------------------------------------------------------------------- #
def lesiones() -> dict[str, list[dict]]:
    """Mapa nombre_equipo -> [{'jugador': ..., 'estado': 'Out'}, ...]. Si falla, {}."""
    try:
        data = _get(f"{BASE}/injuries")
    except RuntimeError:
        return {}
    return parse_lesiones(data)


def parse_lesiones(data: dict) -> dict[str, list[dict]]:
    res: dict[str, list[dict]] = {}
    for eq in data.get("injuries", []):
        nombre = eq.get("displayName") or (eq.get("team") or {}).get("displayName")
        lista = [{"jugador": (i.get("athlete") or {}).get("displayName", "?"),
                  "estado": i.get("status", "")} for i in eq.get("injuries", [])]
        if nombre:
            res[nombre] = lista
    return res


def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)

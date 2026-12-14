"""Descarga de datos públicos de ESPN (sin API key)."""

from __future__ import annotations

import json
import urllib.request
from datetime import date, datetime, timezone
from urllib.error import URLError, HTTPError

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
HEADERS = {"User-Agent": "Mozilla/5.0 (analizador-nba)"}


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
    comps = evento.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    local = visita = None
    for c in comp.get("competitors", []):
        equipo = c.get("team", {})
        info = {
            "id": str(equipo.get("id")),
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


# --------------------------------------------------------------------------- #
# Historial de cada equipo
# --------------------------------------------------------------------------- #
def juegos_del_equipo(team_id: str, antes_de: datetime) -> list[dict]:
    data = _get(f"{BASE}/teams/{team_id}/schedule")
    return parse_calendario(data, team_id, antes_de)


def parse_calendario(data: dict, team_id: str, antes_de: datetime) -> list[dict]:
    """Juegos terminados del equipo antes de `antes_de`, ordenados por fecha."""
    juegos = []
    for ev in data.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        if not comp.get("status", {}).get("type", {}).get("completed"):
            continue
        f = _parse_fecha(ev.get("date", ""))
        if f is None or f >= antes_de:
            continue
        propio = rival = None
        for c in comp.get("competitors", []):
            if str(c.get("id", c.get("team", {}).get("id"))) == str(team_id):
                propio = c
            else:
                rival = c
        if not propio or not rival:
            continue
        pf, pc = _num(propio.get("score")), _num(rival.get("score"))
        if pf is None or pc is None:
            continue
        juegos.append({"fecha": f, "local": propio.get("homeAway") == "home",
                       "pf": pf, "pc": pc})
    juegos.sort(key=lambda j: j["fecha"])
    return juegos


# --------------------------------------------------------------------------- #
# Lesiones
# --------------------------------------------------------------------------- #
def lesiones() -> dict[str, list[str]]:
    """Mapa nombre_equipo -> ['Jugador (Out)', ...]. Si falla, devuelve {}."""
    try:
        data = _get(f"{BASE}/injuries")
    except RuntimeError:
        return {}
    res: dict[str, list[str]] = {}
    for eq in data.get("injuries", []):
        nombre = eq.get("displayName") or (eq.get("team") or {}).get("displayName")
        lista = []
        for i in eq.get("injuries", []):
            jugador = (i.get("athlete") or {}).get("displayName", "?")
            estado = i.get("status", "")
            lista.append(f"{jugador} ({estado})")
        if nombre:
            res[nombre] = lista
    return res


def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)

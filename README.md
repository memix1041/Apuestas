# Apuestas

Herramientas de análisis para apuestas deportivas.

## NBA: análisis de los partidos del día

```bash
python3 analizar_nba.py                     # partidos de hoy
python3 analizar_nba.py --fecha 2026-12-25  # otra fecha
python3 analizar_nba.py --json              # salida en JSON
python3 analizar_nba.py --sin-lesiones
```

Solo usa la biblioteca estándar de Python (3.10+); no hay que instalar nada.
Los datos salen de la API pública de ESPN (`site.api.espn.com`), sin API key.

### Qué hace

1. Descarga los partidos del día con sus momios (moneyline, spread y total) cuando ESPN los publica.
2. Descarga el historial de la temporada de cada equipo y calcula: puntos a favor y en contra,
   diferencial neto (temporada y últimos 10), racha y días de descanso (detecta back-to-back).
3. Modelo (`nba/modelo.py`):
   - rating = 65 % diferencial de temporada + 35 % últimos 10, regresado a la media según juegos jugados;
   - margen esperado = rating local − rating visita + 2.3 de ventaja de local ± descanso (B2B −1.8, 3+ días +0.5);
   - probabilidad de ganar / cubrir: Normal(margen, 12); total: Normal(total proyectado, 18).
4. Compara contra el mercado sin vig y calcula el **EV** y el stake con **¼ de Kelly**.
   Marca como VALOR las apuestas con EV ≥ 3 %.
5. Muestra las lesiones reportadas (no entran en el cálculo).

Los parámetros están al inicio de `nba/modelo.py` para ajustarlos.

### Tests

```bash
python3 -m unittest discover -s tests -v
```

> Es un modelo estadístico simple: úsalo como apoyo, no como garantía. Apuesta con responsabilidad.

# Apuestas

Herramientas de análisis para apuestas deportivas.

Solo usan la biblioteca estándar de Python (3.10+); no hay que instalar nada.
Los datos salen de la API pública de ESPN (`site.api.espn.com`), sin API key.
Los partidos ya jugados se guardan en `.cache/` (la primera corrida tarda ~20 s).

## NBA

```bash
python3 backtest_nba.py --guardar   # 1) prueba histórica + calibra (nba/calibracion.json)
python3 analizar_nba.py             # 2) partidos de hoy: moneyline, spread y total
python3 props_nba.py                # 3) props de jugadores de hoy
python3 props_nba.py --lineas props.csv   # evalúa líneas de props de tu casa
```

Opciones comunes: `--fecha YYYY-MM-DD`; `analizar_nba.py --json`; `props_nba.py --jugador doncic`.

### Partidos (`analizar_nba.py`)

- **Modelo**: rating por diferencial de puntos (65 % temporada + 35 % últimos 10, regresado a
  la media) + ventaja de local + descanso (back-to-back) − **lesiones**.
- **Lesiones**: cada baja resta su impacto (Game Score por encima de un suplente) × probabilidad
  de que no juegue (Out 100 %, Day-To-Day 40 %…) × fracción de juegos que sí jugó (si ya se
  perdió casi toda la temporada, el rating del equipo ya lo refleja).
- **Mezcla con el mercado**: `final = W × modelo + (1 − W) × mercado`, con W calibrado.
- Calcula probabilidad, EV y stake con ¼ de Kelly; marca VALOR con EV ≥ 3 %.

### Prueba histórica (`backtest_nba.py`)

Predice cada partido de la temporada usando solo los datos anteriores y lo compara con el
resultado y con la línea de cierre de DraftKings. Con `--guardar` escribe los pesos, las
desviaciones y las correcciones de sesgo en `nba/calibracion.json`.

**Resultado al 14/12/2026 (292 partidos):** el modelo **no mejora al mercado**
(error medio 11.3 pts vs 10.9 del spread; peso óptimo 0 %; en totales acierta 42 %).
Por eso el análisis de partidos usa la línea del mercado y no marca apuestas con valor:
las diferencias del modelo se muestran solo como referencia.

### Props (`props_nba.py`)

- Proyección = ritmo por minuto (65 % temporada + 35 % últimos 10) × minutos esperados
  (últimos 5 y temporada) × factor del rival (lo que permite en esa estadística).
- La probabilidad de Over/Under usa la distribución real de errores del backtest
  (5,350 actuaciones): las stats están sesgadas a la derecha, el jugador supera su promedio
  solo ~46 % de las veces en puntos y ~39 % en triples. Se muestra la mediana (P50).
- Omite a los jugadores *Out*; marca los *Day-To-Day*.
- ESPN no publica líneas de props: se cargan en un CSV.

```csv
jugador,mercado,linea,over,under
Austin Reaves,pts,26.5,-115,-105
Walker Kessler,reb,11.5,+100,-120
```

Mercados: `pts`, `reb`, `ast`, `tpm` (triples), `pra` (pts+reb+ast).

**Limitación:** la proyección de props mejora muy poco a un promedio simple y no se ha podido
probar contra líneas reales (no hay histórico público), así que un EV alto suele significar
que la casa sabe algo (minutos, rol, lesión) que el modelo no ve.

### Tests

```bash
python3 -m unittest discover -s tests -v
```

> Ningún modelo garantiza ganancias. Apuesta con responsabilidad.

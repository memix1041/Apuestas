# Registro de apuestas

`apuestas.csv` lleva todas las apuestas, una por fila.

- `resultado`: ganada, perdida, pendiente, por_confirmar o anulada.
- `ganancia_mxn`: neto (lo cobrado menos lo apostado). En una apuesta gratis se cuenta todo lo cobrado.
- `mi_prob`: la probabilidad que le dio el análisis antes del partido.
- Alerta: cualquier apuesta de 300 MXN o más se marca en `notas`.

## Presupuesto

- Presupuesto inicial: 462 MXN (a partir del 31/12/2026).
- `depositos.csv` registra cada depósito y retiro en cada casa.

## Casino

- `casino.csv` lleva aparte las jugadas de casino (blackjack, etc.), para no mezclarlas con las apuestas deportivas.

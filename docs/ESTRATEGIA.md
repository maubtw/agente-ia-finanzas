# Estrategia y reglas de operación

> **Resumen honesto.** En TE (2025-07-29 → 2026-11-29), después de comisiones (0.10 % por lado) y
> deslizamiento (0.05 %), la estrategia con el GBR terminó en **−0.59 %** (DD máx. −3.28 %).
> Comprar y mantener perdió **−49.32 %** (DD −52.96 %) y el efectivo, 0 %. La estrategia **no le
> gana al efectivo**. La diferencia enorme contra comprar y mantener viene de la **baja exposición**
> (≈18 % del patrimonio en promedio, por el tamaño basado en riesgo) en un mercado bajista, no de que el
> modelo prediga bien. Ver [MODELO.md](MODELO.md).

## 1. Reglas (un solo código para backtest y simulación)

Las reglas viven en [`backend/app/strategy/rules.py`](../backend/app/strategy/rules.py) (función pura
`evaluar`). El backtest ([`engine/backtest.py`](../backend/app/engine/backtest.py)) y el ciclo en vivo
([`engine/ciclo.py`](../backend/app/engine/ciclo.py)) llaman al **mismo**
[`Simulador.paso()`](../backend/app/engine/nucleo.py), que siempre sigue este orden para la vela cerrada *d*:

1. **Apertura de d:** se ejecuta la orden decidida al cierre de *d−1* (precio = apertura ± 0.05 %).
2. **Durante d:** el PaperBroker revisa SL/TP con `high`/`low`. Si se tocan ambos, se asume primero el **SL**.
3. **Cierre de d:** se marca el patrimonio y se actualizan el drawdown, la pérdida diaria y el kill switch.
4. **Reglas** → propuesta. 5. **LLM** (solo en vivo) confirma o veta. 6. **Motor de riesgo** → orden pendiente.

| Elemento | Regla | Parámetro |
|---|---|---|
| **Entrada** | pronóstico_t > δ **y** cierre_t > SMA20_t **y** sin invalidación **y** el riesgo aprueba | δ = 0.003 (elegido en VA) |
| **Dirección** | **solo largo** | — |
| **Stop loss** | entrada_ref − k_sl × ATR14_t | k_sl = 2.0 |
| **Take profit** | entrada_ref + k_tp × ATR14_t | k_tp = 3.0 (relación 1.5) |
| **Salida por tiempo** | la posición cumplió N días | N = 10 |
| **Salida por señal** | pronóstico_t < 0 | — |
| **Invalidación** | dato con > 26 h · vol20 > p95 de TR (0.0644) · modelo no disponible · LLM no disponible (en vivo) | — |
| **Ejecución** | señal al cierre de t, ejecución en la apertura de t+1; si esa apertura ya está fuera de [SL, TP], la entrada se cancela | deslizamiento 0.05 % |
| **Costos** | comisión por lado | 0.10 % (principal), 0 % (sensibilidad) |

`entrada_ref` es el cierre de t, conocido al decidir. Así **SL, TP y tamaño quedan fijados antes de la
orden**. Si la apertura de t+1 sube, el broker reduce la cantidad para que el riesgo real no pase del aprobado.

Motivos de salida permitidos (`MOTIVOS_SALIDA`): `STOP_LOSS`, `TAKE_PROFIT`, `SALIDA_TIEMPO`,
`SALIDA_SENAL`, `FIN_DEL_PERIODO` (solo backtest) y `DETENCION_MANUAL`.

### Cómo se demuestra que se cumplen

- [`tests/test_cumplimiento.py`](../backend/tests/test_cumplimiento.py) recorre **cada operación** del
  backtest sintético y de [`reports/trades_TE.csv`](../reports/trades_TE.csv). Verifica que:
  1. el SL y el TP se definieron en una decisión **anterior** a la entrada;
  2. el riesgo planeado (con costos) fue ≤ 1 % del patrimonio;
  3. todo motivo de salida es uno de los definidos;
  4. nunca hubo dos posiciones a la vez ni ventas sin posición (cortos);
  5. cada salida por SL o TP ocurrió dentro del rango high/low de su vela;
  6. una salida por SL sin gap no perdió más que el riesgo planeado;
  7. ninguna compra ocurrió sin que las reglas la propusieran.
- [`tests/test_estrategia_riesgo.py`](../backend/tests/test_estrategia_riesgo.py): cada regla, cada
  invalidación, el SL que gana sobre el TP y la ejecución en la apertura de t+1.
- [`tests/test_ciclo.py`](../backend/tests/test_ciclo.py): el ciclo en vivo produce **las mismas
  operaciones** que el backtest con las mismas velas.

## 2. ¿Por qué solo largo?

1. **Restricción de mercado:** en MEXC **spot** no se puede vender en corto sin margen
   (`exchangeInfo` de BTCUSDT: `isMarginTradingAllowed: false`, `permissions: ["SPOT"]`).
2. **Restricción del protocolo:** prohíbe apalancamiento y ventas en corto.
3. **Sesgo histórico:** BTC tiene deriva positiva en el largo plazo (en TR subió en el 51.0 % de los días;
   cierre de 7,265 USDT el 2017-11-14 a 69,988 USDT el 2024-03-26).
4. **Evidencia en VA** (solo como evidencia; [`scripts/analisis_cortos.py`](../backend/scripts/analisis_cortos.py)
   vive fuera de `app/` y la app no puede abrir cortos). Con las reglas espejo y los mismos costos:

| VA (2024-03-27 → 2025-07-28) | Rend. neto | Máx. DD | Sharpe | Operaciones | Profit factor |
|---|---|---|---|---|---|
| Solo largo (la estrategia) | **+2.03 %** | −2.67 % | 0.52 | 45 | 1.29 |
| Solo corto (espejo, evidencia) | −1.13 % | −2.38 % | −0.55 | 24 | 0.86 |

## 3. Elección de δ (solo en VA)

δ se eligió entre 5 valores fijados de antemano (`DELTAS_CANDIDATOS`). El criterio fue el **máximo
rendimiento neto en VA** con al menos 5 operaciones. k_sl, k_tp y N **no** se optimizaron (ver RIESGO.md).

| δ | Rend. neto VA | Máx. DD | Sharpe | Operaciones | Win rate |
|---|---|---|---|---|---|
| 0.000 | −1.86 % | −5.96 % | −0.33 | 64 | 38 % |
| 0.001 | −2.72 % | −5.89 % | −0.56 | 57 | 35 % |
| 0.002 | +1.03 % | −2.96 % | 0.26 | 48 | 42 % |
| **0.003** ← elegido | **+2.03 %** | −2.67 % | 0.52 | 45 | 47 % |
| 0.005 | +1.26 % | −3.03 % | 0.35 | 30 | 43 % |

La curva no es monótona en δ. Eso indica que la diferencia entre umbrales es en buena parte ruido,
y por eso el δ elegido probablemente está sobreajustado a VA (lo confirma TE). A la referencia lineal
se le eligió su propio δ en VA por justicia (δ = 0.000; +3.65 % en VA).

## 4. Resultados en TE

TE se evaluó **una sola vez** (`python -m scripts.backtest --evaluar-te`), con todo congelado. Capital:
50,000 USDT. Artefactos: [`reports/backtest_TE.json`](../reports/backtest_TE.json),
[`reports/trades_TE.csv`](../reports/trades_TE.csv), [`reports/equity_TE.png`](../reports/equity_TE.png).

| Escenario | Rend. neto | CAGR | Máx. DD | Sharpe | Sortino | Profit factor | Win rate | Ops | Comisiones (USDT) | Desliz. (USDT) | Meses + |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **Estrategia (GBR) — principal** | **−0.59 %** | −0.44 % | −3.28 % | −0.13 | −0.19 | 0.89 | 50 % | 26 | 454.62 | 227.31 | 35 % |
| Estrategia (GBR), comisión 0 % | +0.33 % | +0.25 % | −3.24 % | 0.09 | 0.14 | 1.06 | 54 % | 26 | 0.00 | 236.78 | 35 % |
| Estrategia (lineal, δ=0) | +0.39 % | +0.29 % | −2.85 % | 0.11 | 0.17 | 1.05 | 54 % | 35 | 593.49 | 296.75 | 29 % |
| Reglas sin modelo (ablación) | −2.73 % | −2.05 % | −5.82 % | −0.43 | −0.65 | 0.81 | 37 % | 35 | 613.87 | 306.93 | 18 % |
| Comprar y mantener | −49.32 % | −39.85 % | −52.96 % | −0.98 | −1.33 | — | — | 1 | 75.32 | 37.65 | 35 % |
| Efectivo | 0.00 % | 0.00 % | 0.00 % | — | — | — | — | 0 | 0 | 0 | — |

![Curva de patrimonio en TE](../reports/equity_TE.png)

Detalle de la estrategia principal en TE: salidas por señal 21, stop loss 3, take profit 2; duración
media 3.2 días; mejor operación +661.85 USDT, peor −497.44 USDT (≈ −1 R, como diseñó el motor de riesgo);
R promedio −0.02; 0 entradas canceladas; kill switch no activado. El máximo drawdown (−3.28 %) fue del
2025-08-13 al 2026-07-16.

Rendimiento mensual de la estrategia en TE (%): 2025-08 −0.30 · 09 −1.21 · 10 −1.00 · 11 0.00 ·
12 +0.24 · 2026-01 +0.17 · 02 0.00 · 03 +0.49 · 04 +0.75 · 05 −0.18 · 06 −1.00 · 07 −0.48 · 08 +2.77 ·
09 −0.97 · 10 +0.21 · 11 0.00. En los meses peores para BTC (2025-11 −17.5 %, 2026-02 −14.9 %,
2026-06 −20.4 %, 2026-11 −22.7 %) la estrategia perdió como máximo −1.00 %.

### Consistencia entre periodos (walk-forward en TR+VA, mismo motor, modelo reentrenado por pliegue)

| Pliegue | Periodo | Estrategia | Máx. DD | Comprar y mantener | Máx. DD B&H | Ops |
|---|---|---|---|---|---|---|
| 1 | 2021-10-12 → 2022-07-15 | −3.65 % | −5.82 % | −63.86 % | −71.91 % | 23 |
| 2 | 2022-07-16 → 2023-04-18 | +1.88 % | −3.21 % | +45.36 % | −35.45 % | 27 |
| 3 | 2023-04-19 → 2024-01-20 | +2.87 % | −1.27 % | +36.84 % | −20.00 % | 20 |
| 4 | 2024-01-21 → 2024-10-23 | +3.31 % | −3.44 % | +59.41 % | −26.15 % | 27 |
| 5 | 2024-10-24 → 2025-07-28 | +0.37 % | −3.03 % | +76.56 % | −28.10 % | 27 |
| VA | 2024-03-27 → 2025-07-28 | +2.03 % | −2.67 % | +68.18 % | −28.10 % | 45 |
| **TE** | 2025-07-29 → 2026-11-29 | **−0.59 %** | −3.28 % | −49.32 % | −52.96 % | 26 |

## 5. Análisis

- **Rentabilidad:** casi nula en todos los periodos (entre −3.65 % y +3.31 % por periodo de ~9 meses). Con
  1 % de riesgo y stops a 2×ATR, la exposición media es ≈18 % del patrimonio. La estrategia **nunca** captura
  las subidas de BTC (pierde por mucho contra comprar y mantener en los 4 periodos alcistas) y **sí** evita
  las caídas (pliegue 1 y TE).
- **Pérdida máxima:** el drawdown nunca pasó de −5.82 % en ningún periodo, contra −20 % a −72 % de comprar y
  mantener. La peor operación de TE perdió 497 USDT (≈ 1 % del patrimonio), justo lo que permite el motor de riesgo.
- **Consistencia:** positiva en 4 de 5 pliegues y en VA, negativa en TE. En los pliegues el profit factor es
  cercano a 1. La rentabilidad no es estable; el **control de pérdida** sí lo es.
- **¿Aporta el modelo?** Poco y no de forma robusta. En TE la estrategia con el GBR (−0.59 %) quedó **por
  debajo** de la que usa la regresión lineal (+0.39 %), pero **por encima** de las mismas reglas sin modelo
  (−2.73 %). El filtro de pronóstico reduce operaciones malas, pero no basta para pagar los costos.
- **Costos:** la comisión de 0.10 % por lado cuesta ≈0.9 puntos porcentuales en TE (−0.59 % contra +0.33 %
  con comisión 0). Las salidas por señal (21 de 26) generan mucha rotación con un pronóstico ruidoso.

## 6. Limitaciones

- Una sola serie y un régimen de TE muy bajista: comparar contra comprar y mantener favorece a cualquier
  estrategia de baja exposición.
- Ejecución a precio de apertura más deslizamiento fijo; no se modelan libro de órdenes ni latencia.
- Las salidas por SL o TP usan solo high/low diario (no el orden intradía real), y por eso se asume
  conservadoramente el SL primero.
- δ se eligió entre 5 valores en VA y la curva no es monótona: hay riesgo de sobreajuste (TE lo sugiere).

# Modelo de pronóstico — BTCUSDT diario (`btcusdt-1d-v2`)

> **Resumen honesto.** El modelo de ML (GradientBoosting) **no supera al pronóstico cero en TE**,
> ni en MAE ni en RMSE. Su precisión direccional en TE (52.35 %) no es estadísticamente distinta
> de 50 % (p = 0.16). La comparación de la estrategia **después de costos** contra comprar y
> mantener está en [ESTRATEGIA.md](ESTRATEGIA.md#resultados-en-te). Ninguna cifra de este
> documento se ajustó viendo TE.

## 1. Datos

| Campo | Valor |
|---|---|
| Fuente | MEXC Spot API v3, `GET /api/v3/klines`, `interval=1d`, paginada con `startTime/endTime` (500 por página) |
| Archivo versionado | [`data/btcusdt_1d_2026-12-01.csv`](../data/btcusdt_1d_2026-12-01.csv) + `.meta.json` (fuente, fecha de descarga, periodo, SHA-256, auditoría, reglas del par) |
| Periodo | 2017-10-25 → 2026-11-30 (UTC, fecha de apertura de la vela) |
| Velas | 3,323 cerradas |
| Auditoría | 0 duplicadas · orden estrictamente creciente · 1 día faltante (2019-03-20, **no se rellena**: las filas cuya ventana lo cruza se descartan) · 0 velas OHLC inconsistentes · vela abierta del 2026-12-01 **excluida** |

Script: `cd backend && python -m scripts.descargar_datos`.

## 2. Objetivo y variables (solo información hasta t)

- **Objetivo:** `y_t = P_{t+1} / P_t − 1` (rendimiento simple cierre a cierre del día siguiente).
- **Variables (24)**, en [`backend/app/features/indicadores.py`](../backend/app/features/indicadores.py):

| Variable | Definición |
|---|---|
| `r_t-0 … r_t-19` | 20 rendimientos rezagados `C_{t-k}/C_{t-k-1} − 1` |
| `dist_sma20` | `C_t / SMA20_t − 1` |
| `vol20` | desviación estándar de los últimos 20 rendimientos |
| `rsi14` | RSI de 14 días con medias simples (Cutler) |
| `atr14_pct` | `ATR14_t / C_t`, ATR = media simple de 14 rangos verdaderos |

Todas las ventanas son `rolling` hacia atrás. RSI y ATR usan medias simples (no la recursión de
Wilder) para que la variable dependa solo de una ventana finita y así el backtest y el ciclo
en vivo produzcan **exactamente** el mismo número. Una fila solo es válida si sus 21 velas previas son
días consecutivos.

**Prueba de no fuga:** `tests/test_modelo.py::test_variables_no_usan_informacion_futura` altera y
trunca las velas posteriores a *t* y comprueba que ninguna variable de *t* cambia.

## 3. Partición y validación

Partición temporal **70 / 15 / 15 por fecha del objetivo** ([`scripts/comun.py`](../backend/scripts/comun.py)),
con `assert` de que no hay traslape entre conjuntos (también se prueba en `test_particion_temporal_sin_traslape`):

| Conjunto | Filas | Fechas de t | Fechas del objetivo |
|---|---|---|---|
| TR | 2,282 | 2017-11-14 → 2024-03-26 | 2017-11-15 → 2024-03-27 |
| VA | 489 | 2024-03-27 → 2025-07-28 | 2024-03-28 → 2025-07-29 |
| TE | 489 | 2025-07-29 → 2026-11-29 | 2025-07-30 → 2026-11-30 |

- `StandardScaler` ajustado **solo con TR**.
- Referencias: **pronóstico cero** (`ŷ = 0`, equivalente a paseo aleatorio en precio) y **regresión lineal**.
- Candidatos de ML: 8 configuraciones de `GradientBoostingRegressor` y 4 de `MLPRegressor`.
  La configuración se eligió **solo por RMSE en VA**:

| Candidato | RMSE VA |
|---|---|
| **GBR(n=300, prof=3, lr=0.05)** ← elegido | **0.024893** |
| GBR(n=300, prof=2, lr=0.05) | 0.024948 |
| GBR(n=100, prof=2, lr=0.01) | 0.024963 |
| GBR(n=100, prof=3, lr=0.01) | 0.024970 |
| GBR(n=100, prof=2, lr=0.05) | 0.024980 |
| GBR(n=300, prof=3, lr=0.01) | 0.024994 |
| GBR(n=300, prof=2, lr=0.01) | 0.024995 |
| GBR(n=100, prof=3, lr=0.05) | 0.025011 |
| MLP(capas=(32,16), alpha=1.0) | 0.025110 |
| MLP(capas=(16,), alpha=1.0) | 0.031254 |
| MLP(capas=(32,16), alpha=0.01) | 0.061257 |
| MLP(capas=(16,), alpha=0.01) | 0.071770 |

- **TE se evaluó una sola vez** (`python -m scripts.entrenar_modelo --evaluar-te`), con el modelo ya
  congelado. Los SHA-256 de los `.pkl` antes y después de esa corrida son idénticos (`modelo c45e9e48…`).

## 4. Resultados

| Conjunto | Modelo | MAE | RMSE | Precisión direccional | p-valor (DA>50 %) |
|---|---|---|---|---|---|
| TR | Pronóstico cero | 0.025614 | 0.038878 | — | — |
| TR | Regresión lineal | 0.025621 | 0.038392 | 52.63 % | 0.006 |
| TR | GBR (ML) | 0.019843 | 0.027740 | 69.72 % | 0.000 |
| VA | Pronóstico cero | 0.017909 | 0.025000 | — | — |
| VA | Regresión lineal | 0.018116 | 0.025097 | 53.78 % | 0.052 |
| VA | GBR (ML) | 0.017964 | **0.024893** | 51.33 % | 0.294 |
| **TE** | **Pronóstico cero** | **0.015641** | **0.022240** | — | — |
| TE | Regresión lineal | 0.016124 | 0.022529 | 50.10 % | 0.500 |
| TE | GBR (ML) | 0.016026 | 0.022446 | 52.35 % | 0.160 |

Precisión direccional de «siempre sube»: TR 51.01 %, VA 51.12 %, TE 47.85 %.

### Walk-forward (ventana expansiva, 5 pliegues sobre TR+VA)

| Pliegue | Evalúa | RMSE cero | RMSE lineal | RMSE GBR | DA GBR |
|---|---|---|---|---|---|
| 1 | 2021-10-12 → 2022-07-15 | **0.035386** | 0.035749 | 0.036230 | 51.3 % |
| 2 | 2022-07-16 → 2023-04-18 | **0.029057** | 0.029526 | 0.030035 | 50.9 % |
| 3 | 2023-04-19 → 2024-01-20 | **0.021295** | 0.021768 | 0.021767 | 48.7 % |
| 4 | 2024-01-21 → 2024-10-23 | 0.027660 | 0.027732 | **0.027431** | 52.7 % |
| 5 | 2024-10-24 → 2025-07-28 | 0.024514 | **0.024385** | 0.024515 | 48.9 % |

El GBR gana al pronóstico cero en **1 de 5** pliegues. En cada pliegue el modelo se entrena solo con datos
anteriores, pero los pliegues 4 y 5 cruzan el periodo de VA, que se usó para elegir la configuración, así que
esos dos pliegues son ligeramente optimistas.

## 5. Interpretación

1. **¿Supera a la referencia?** En error de pronóstico, **no**: en TE el pronóstico cero tiene menor
   MAE y menor RMSE que la regresión lineal y que el GBR. La mejora en VA (−0.4 % de RMSE) fue
   producto de elegir el mejor de 12 candidatos en ese mismo conjunto (sesgo de selección), y no se sostuvo.
2. **Sobreajuste visible:** en TR el GBR tiene 69.7 % de precisión direccional; fuera de muestra
   cae a ~51–52 %. Con 2,282 filas y rendimientos diarios casi impredecibles, la capacidad del GBR
   aprende ruido.
3. **Dirección:** 52.35 % en TE con p = 0.16, no es distinguible de una moneda. En TE BTC subió en
   menos de la mitad de los días (47.85 %).
4. **Después de costos:** la estrategia que usa este pronóstico se compara contra comprar y mantener y
   contra el efectivo en [ESTRATEGIA.md](ESTRATEGIA.md#resultados-en-te). El modelo es una entrada más
   de reglas con filtro de tendencia y stops; sin una ventaja estadística del modelo, cualquier
   resultado de la estrategia proviene sobre todo de esas reglas y del régimen del mercado.

## 6. Limitaciones

- Un solo activo, una sola frecuencia (diaria) y ~3,300 observaciones; los rendimientos diarios de BTC
  son cercanos a un paseo aleatorio, así que el techo de predictibilidad es bajo.
- Cambios de régimen (2017–2018, 2021, 2022, 2024) hacen que TR no se parezca a TE (la volatilidad en TE
  es ~40 % menor que en TR).
- Solo variables de precio. No hay datos on-chain, de derivados ni de sentimiento.
- Se eligió por RMSE, que no es lo mismo que la rentabilidad. Elegir por rentabilidad en VA tendría
  aún más riesgo de sobreajuste.
- El walk-forward se limita a TR+VA para no tocar TE; los pliegues 4 y 5 cruzan VA (usado para elegir la configuración).
- El modelo Keras de la práctica (20 rezagos) no se incluyó: no estaba disponible en el repositorio y su
  contrato (20 variables) no coincide con el de esta versión (24). La carga segura con SHA-256 admite
  agregarlo como otra versión en `backend/modelos/`.

## 7. Artefactos

`backend/modelos/btcusdt-1d-v2/`: `modelo.pkl` (GBR), `escalador.pkl` (TR), `modelo_lineal.pkl`
(referencia) y [`model_card.json`](../backend/modelos/btcusdt-1d-v2/model_card.json) (versión, fecha,
variables, métricas por conjunto, selección en VA, walk-forward, fechas de corte, umbral de volatilidad
p95 de TR = 0.06438, hashes y caso de prueba). El backend verifica los hashes **antes** de abrir los
`.pkl` y repite el caso de prueba al arrancar (`GET /api/modelo/verificar`).

Reproducir: `cd backend && python -m scripts.entrenar_modelo` (sin TE) o `--evaluar-te`.

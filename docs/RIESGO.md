# Control de riesgo

El motor de riesgo ([`backend/app/risk/engine.py`](../backend/app/risk/engine.py)) es **determinista**:
mismas entradas, misma salida, sin LLM. Se ejecuta **antes de cada orden** (después de las reglas y del
LLM) y puede rechazarla. Cada verificación se guarda como
`{nombre, aprobado, motivo, valor, limite}` y cada rechazo queda en la tabla `rechazos` de SQLite
(visible en `GET /api/decisiones/{id}`, `GET /api/agente/rechazos` y en la UI).

## Límites y justificación

| Límite | Valor | Verificación | Por qué este valor |
|---|---|---|---|
| Riesgo por operación | **1 %** del patrimonio | `tamano_por_riesgo` | Con 1 % hacen falta ~16 pérdidas completas seguidas para llegar al 15 % de drawdown (0.99¹⁶ ≈ 0.85). Con un win rate cercano a 50 %, la probabilidad de 16 pérdidas seguidas es ≈ 0.5¹⁶ ≈ 1.5·10⁻⁵. El 1–2 % es la regla de dimensionamiento más usada; se eligió el extremo conservador porque el modelo **no tiene ventaja demostrada** (MODELO.md). |
| Tamaño de posición | `1 % · patrimonio / riesgo_por_unidad` | `tamano_por_riesgo` | El riesgo por unidad incluye comisión y deslizamiento de entrada y salida: `p·(1+s)·(1+c) − SL·(1−s)·(1−c)`. Así el 1 % es la pérdida **neta** si se toca el SL. |
| Exposición máxima | **100 %** del efectivo | `exposicion_maxima` | Sin apalancamiento (lo exige el protocolo). Si el SL está muy cerca, el 1 % pediría más BTC del que se puede pagar, y se acota. El límite no se puede subir de 1.0 (`limites.py`). |
| Pérdida diaria máxima | **3 %** | `perdida_diaria` | Con 1 % por operación y máximo una posición, perder 3 % en un día solo ocurre con un gap extremo por debajo del SL (≈3 R). Es una alarma de evento anómalo: ese día no se abren entradas. |
| Drawdown máximo (kill switch) | **15 %** | `drawdown_maximo` | 15 pérdidas de 1 R seguidas, algo improbable si la estrategia funciona como se diseñó. Llegar ahí indica que el modelo o el régimen dejaron de comportarse como en la validación. El kill switch **bloquea nuevas entradas** hasta que un operador con API key lo revise. Para recuperar un 15 % se necesita +17.6 %; un 25 % ya exigiría +33 %. |
| Posiciones simultáneas | **1** | `max_posiciones` | Un solo activo y una sola señal diaria. Una segunda posición en el mismo activo solo duplicaría el riesgo. Fijo en 1 (no configurable). |
| SL y TP | **obligatorios** | `stop_loss_obligatorio`, `take_profit_obligatorio` | Sin ellos no hay forma de calcular el tamaño por riesgo. Se exige `0 < SL < entrada < TP`. |
| Relación TP/SL | **≥ 1.5** | `relacion_tp_sl` | Con TP = 1.5 R el punto de equilibrio está en un win rate de 40 % (antes de costos). Así la estrategia no necesita acertar más de la mitad de las veces. |
| k_sl | **2 × ATR14** | (regla) | El ATR14 diario de BTC es ≈3.7–4.7 % (mediana en VA/TR). Un stop a 1 ATR estaría dentro del ruido de un solo día; 2 ATR (~8–9 %) solo salta si el movimiento es mayor que dos días típicos. |
| k_tp | **3 × ATR14** | (regla) | 3/2 = 1.5, la relación mínima. Un TP más lejos casi nunca se alcanzaría antes de la salida por tiempo (N = 10 días). |
| N (salida por tiempo) | **10 días** | (regla) | El pronóstico es para 1 día; mantener la posición mucho más tiempo ya no se apoya en la señal. 10 días ≈ el tiempo para que el precio recorra ~3 ATR con la volatilidad típica (√10 ≈ 3.2). |
| Tamaño mínimo y precisión del par | `exchangeInfo` | `minimo_del_par`, `precision_del_par` | BTCUSDT en MEXC: paso 0.000001 BTC, precio con 2 decimales y nocional mínimo de 1 USDT ([`data/reglas_par_btcusdt.json`](../data/reglas_par_btcusdt.json)). La cantidad se redondea **hacia abajo**, así que nunca aumenta el riesgo. |
| Confianza mínima del LLM | **0.6** | (política IA) | Por debajo de 0.6 el LLM no se considera confirmación y la entrada se veta (IA.md). |
| Solo largo / sin cortos | fijo | `solo_largo`, `sin_cortos` | ESTRATEGIA.md §2. Una venta solo puede cerrar la posición larga abierta. |

k_sl, k_tp, N y los límites **se fijaron antes de ver los datos de VA o TE** y no se optimizaron. Así se
evita sobreajustar la gestión de riesgo a un periodo.

## ¿Quién puede cambiar los límites?

Solo el servidor. `GET /api/agente/config` los muestra; `PUT /api/agente/config` exige `X-API-Key` y
vuelve a validar los rangos con Pydantic ([`risk/limites.py`](../backend/app/risk/limites.py)):
riesgo 0.1–2 %, exposición ≤ 100 %, pérdida diaria 0.5–5 %, drawdown 5–25 %, máximo 1 posición y confianza
0.5–0.95. **Ningún cambio puede apagar un control.** Cada cambio queda en la bitácora con el valor anterior
y el nuevo. La UI solo muestra los límites.

## Resultados de riesgo (backtest con el mismo motor)

| Periodo | Máx. DD estrategia | Máx. DD comprar y mantener | Peor operación | Kill switch |
|---|---|---|---|---|
| Walk-forward 1 (bajista, 2021-10 → 2022-07) | −5.82 % | −71.91 % | — | no |
| VA | −2.67 % | −28.10 % | — | no |
| **TE** | **−3.28 %** | **−52.96 %** | −497.44 USDT (≈ −1.0 R) | no |

- La peor operación de TE perdió 497 USDT con un patrimonio de ~49,700 USDT: **el 1 % diseñado**, con costos incluidos.
- No hubo gaps que perforaran el SL en TE: las 3 salidas por SL (2025-09-22, 2025-10-10 y 2026-06-24) se ejecutaron en el SL menos el 0.05 % de deslizamiento. Sus pérdidas (−497.44, −492.46 y −494.68 USDT) son **exactamente** el riesgo planeado.
- El peor día de TE fue −1.18 % (límite 3 %) y el drawdown nunca se acercó al 15 %.
- Las pruebas fuerzan los casos extremos: `test_kill_switch_bloquea_entradas_tras_drawdown`,
  `test_kill_switch_por_drawdown_y_perdida_diaria`, `test_gap_bajo_el_sl_sale_en_la_apertura` y
  `test_apertura_mas_alta_reduce_cantidad_para_no_exceder_el_riesgo`.

**Costo de oportunidad:** el control de riesgo hace que la estrategia casi nunca tenga más del ~20 % del
capital en BTC. Eso limita las pérdidas en mercados bajistas, pero también deja fuera las subidas
(ESTRATEGIA.md §5). Para un agente académico sin ventaja demostrada en el pronóstico, es la decisión correcta.

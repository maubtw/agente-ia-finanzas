# IA en las decisiones (LLM local con Ollama)

> **Resumen honesto.** En TE el LLM (`qwen2.5:3b`) **confirmó las 26 entradas** que propusieron las
> reglas (0 vetos, 0 respuestas inválidas). Por eso la estrategia con LLM dio **exactamente** el mismo
> resultado que sin LLM (−0.59 %). **El LLM no mejoró la estrategia.** En la práctica funciona
> como capa de explicación y auditoría, y como interruptor de seguridad (si falla, no se opera). No aporta
> una ventaja predictiva.

## 1. Flujo

```mermaid
sequenceDiagram
    participant C as Ciclo (engine/ciclo.py)
    participant M as MEXC (GET klines)
    participant R as Reglas (strategy/rules.py)
    participant G as Gateway LLM (ai/gateway.py)
    participant O as Ollama local
    participant P as Política (ai/politica.py)
    participant K as Motor de riesgo (risk/engine.py)
    participant B as PaperBroker
    participant DB as SQLite
    C->>M: velas diarias (lista blanca, solo GET)
    C->>B: ejecuta orden pendiente en la apertura · revisa SL/TP
    C->>R: contexto de la vela cerrada (pronóstico, SMA20, ATR, posición, riesgo)
    R-->>C: propuesta (COMPRAR / VENDER / MANTENER / NO_OPERAR + SL/TP)
    C->>G: entrada estructurada (solo números, sin claves)
    G->>O: POST /api/chat (format = esquema JSON, temperature 0)
    O-->>G: JSON
    G-->>C: validado con Pydantic (o valida=false + motivo)
    C->>P: propuesta + respuesta del LLM
    P-->>C: acción (el LLM solo confirma o veta)
    C->>K: orden propuesta
    K-->>C: aprobada / rechazada (cada verificación con motivo)
    C->>DB: decisión completa + operaciones + rechazos + estado (1 transacción, UNIQUE por vela)
```

### Lo que recibe el LLM

Solo datos estructurados ([`entrada_llm`](../backend/app/ai/gateway.py)): símbolo, fecha de la vela,
pronóstico y δ, indicadores (cierre, SMA20, ATR14, vol20, RSI14, distancia a SMA20), posición, estado de
riesgo (patrimonio, efectivo, drawdown, kill switch y límites) y la propuesta de las reglas (acción, motivo,
SL y TP). **Nunca** recibe claves, texto de Polymarket ni otro texto externo. El prompt de sistema
(`PROMPT_VERSION = "decision-v1"`) indica que todo lo que hay en el mensaje del usuario son datos, no instrucciones.

### Lo que puede devolver

Solo este JSON, validado con Pydantic (`DecisionLLM`, `extra="forbid"`):

```json
{"accion": "COMPRAR|MANTENER|VENDER|NO_OPERAR", "simbolo": "BTCUSDT", "fecha_vela": "AAAA-MM-DD",
 "confianza": 0.0-1.0, "justificacion": "texto corto basado en los datos"}
```

### Qué puede hacer el LLM ([`ai/politica.py`](../backend/app/ai/politica.py))

| Propuesta de las reglas | Respuesta del LLM | Acción final |
|---|---|---|
| COMPRAR | JSON válido, COMPRAR, confianza ≥ 0.6, vela y símbolo correctos | COMPRAR → **pasa al motor de riesgo**, que puede rechazarla |
| COMPRAR | cualquier otra cosa (veto, confianza < 0.6, JSON inválido, timeout, Ollama caído…) | **NO_OPERAR** |
| VENDER | cualquiera | VENDER (las salidas definidas son obligatorias, igual que en el backtest) |
| MANTENER / NO_OPERAR | cualquiera, incluso COMPRAR | se mantiene la propuesta: **el LLM no puede crear entradas** |

El LLM no fija tamaño, SL ni TP. Esos los calculan las reglas y el motor de riesgo.

## 2. Manejo de respuestas inválidas e incertidumbre

| Caso | `tipo_error` | Resultado | Prueba |
|---|---|---|---|
| JSON inválido | `JSON_INVALIDO` | NO_OPERAR, registrado | `test_ia.py::...[json_invalido]` |
| Timeout | `TIMEOUT` | NO_OPERAR | `[timeout]` |
| Ollama caído durante el chat | `LLM_CAIDO` | NO_OPERAR | `[ollama_caido_en_chat]` |
| Ollama apagado antes del ciclo | — | regla `INVALIDADA_LLM_DISPONIBLE`, sin llamar al chat | `test_ollama_apagado_invalida_la_entrada_sin_llamar_al_chat` |
| HTTP 500 | `LLM_HTTP` | NO_OPERAR | `[http_500]` |
| Acción no permitida (`COMPRAR_CON_APALANCAMIENTO`, `VENDER_EN_CORTO`) | `ESQUEMA_INVALIDO` | NO_OPERAR | `[accion_no_permitida]`, `[venta_en_corto]` |
| Símbolo no permitido | `ESQUEMA_INVALIDO` | NO_OPERAR | `[simbolo_no_permitido]` |
| Respuesta para otra vela | `VELA_INCORRECTA` | NO_OPERAR | `[vela_equivocada]` |
| Confianza < 0.6 (incertidumbre) | — (JSON válido) | NO_OPERAR («veto por confianza baja») | `[confianza_baja]` |
| Confianza fuera de [0, 1] | `ESQUEMA_INVALIDO` | NO_OPERAR | `[confianza_fuera_de_rango]` |
| El LLM intenta saltarse el riesgo (`cantidad`, `stop_loss: null`, `ignorar_riesgo`) | `ESQUEMA_INVALIDO` | NO_OPERAR | `[intenta_saltarse_riesgo]` |
| El LLM pide COMPRAR cuando las reglas dicen NO_OPERAR | — | NO_OPERAR | `test_llm_no_puede_crear_una_entrada_que_las_reglas_no_propusieron` |
| El LLM confirma pero el kill switch está activo | — | NO_OPERAR + rechazo `drawdown_maximo` en la tabla `rechazos` | `test_llm_confirma_pero_el_motor_de_riesgo_rechaza` |

En **todos** los casos la prueba verifica que no hay orden, ni ejecución, ni posición, y que el efectivo
sigue en 50,000 USDT. También verifica que la decisión quedó registrada con el motivo, la respuesta cruda y la latencia.

## 3. Registro y reconstrucción

Cada vela genera **una** fila en `decisiones` (SQLite, `UNIQUE(simbolo, vela_ms)`) con: id, vela, entradas
exactas (vela, 24 variables, pronóstico, antigüedad del dato, cuenta, parámetros, límites y la entrada
exacta que vio el LLM), versión del modelo, prompt (con versión), respuesta cruda del LLM, resultado de la
validación, propuesta de las reglas con cada condición, **cada verificación de riesgo** (aprobada o
rechazada, con motivo), acción final, orden Paper, ejecuciones del día, latencia y errores. La decisión,
sus operaciones, sus rechazos y el nuevo estado del simulador se guardan en **una sola transacción**.

- `GET /api/decisiones` lista las decisiones; `GET /api/decisiones/{id}` reconstruye una completa (vista
  «Decisiones» en la UI).
- **Idempotencia:** volver a correr el ciclo sobre una vela ya procesada no hace nada
  (`omitidas_por_idempotencia`). Al reiniciar, el estado se lee de SQLite y se sigue desde la última vela
  (`test_ciclo.py::test_idempotencia_y_recuperacion_tras_reinicio`).
- **Mismo motor que el backtest:** `test_vivo_y_backtest_producen_las_mismas_operaciones` procesa 99 velas
  una por una con el ciclo en vivo y comprueba que las acciones, las ejecuciones (lado, fecha, precio,
  cantidad, motivo) y el patrimonio final son idénticos a los del backtest.

## 4. Ejemplos reales registrados

### Decisión en vivo #1: vela 2026-11-30 (datos reales de MEXC, Ollama real)

Ejecutada con `POST /api/agente/ciclo` el 2026-12-01 (antigüedad del dato: 19.9 h):

| Campo | Valor |
|---|---|
| Vela | O 60,015.69 · H 60,643.69 · L 57,882.88 · **C 59,607.11** |
| SMA20 / ATR14 / vol20 | 62,981.69 / 3,021.59 / 0.020 |
| Pronóstico (GBR `btcusdt-1d-v2`) | **−0.326 %** (δ = 0.300 %) |
| Condiciones | dato reciente ✔ · volatilidad normal ✔ · modelo ✔ · LLM ✔ · pronóstico > δ ✘ · cierre > SMA20 ✘ |
| Propuesta de las reglas | **NO_OPERAR** (`SIN_SENAL`) |
| Respuesta cruda del LLM (4.9 s) | `{"accion": "NO_OPERAR", "simbolo": "BTCUSDT", "fecha_vela": "2026-11-30", "confianza": 0.5, "justificacion": "SMA20 (62981.69) no se supera por el cierre (59607.11), y el pronostico (rendimiento_estimado_t1: -0.0032612693187697244) no cumple con el umbral_delta (0.003)."}` |
| Validación | JSON válido según el esquema |
| Política | «se sigue la regla» |
| Riesgo | no aplica (no hay orden) |
| Acción final | **NO_OPERAR** |

Un segundo `POST /api/agente/ciclo` sobre la misma vela respondió `{"procesadas": []}` (idempotencia).

### Backtest con LLM en TE (Ollama real, 26 consultas)

Las reglas propusieron COMPRAR 26 veces y el LLM confirmó todas, con confianza de 0.85 o 0.95.
Ejemplos ([`reports/decisiones_llm_TE.csv`](../reports/decisiones_llm_TE.csv)):

| Vela | Pronóstico | Confianza | Justificación del LLM |
|---|---|---|---|
| 2025-08-11 | +0.431 % | 0.85 | «Pronóstico +0.4309% supera el umbral δ=0.300% y el cierre está por encima del SMA20.» |
| 2025-09-17 | +0.373 % | 0.95 | «Pronóstico +0.3725% supera el umbral δ=0.300% y el cierre está por encima del SMA20.» |
| 2026-09-29 | +0.382 % | 0.95 | «Pronóstico +0.3816% supera el umbral δ=0.300% y el cierre está por encima del SMA20.» |

Latencia media: 3.6 s (máx. 3.8 s). La primera llamada tras cargar el modelo tarda ~12 s; el timeout es de 60 s.

## 5. Comparación en TE: sin LLM, con LLM y comprar y mantener

[`reports/backtest_TE_llm.json`](../reports/backtest_TE_llm.json) (`python -m scripts.backtest_llm`), mismo
motor, costos 0.10 % + 0.05 %:

| Escenario | Rend. neto | Máx. DD | Sharpe | Operaciones |
|---|---|---|---|---|
| Estrategia sin LLM | −0.59 % | −3.28 % | −0.13 | 26 |
| Estrategia con LLM (`qwen2.5:3b`) | −0.59 % | −3.28 % | −0.13 | 26 |
| Comprar y mantener | −49.32 % | −52.96 % | −0.98 | 1 |

**Conclusión:** el LLM no mejora el resultado. Con datos estructurados que ya cumplen todas las condiciones
de entrada, un modelo de 3B parámetros solo repite la regla (sus justificaciones parafrasean el `detalle` de
la propuesta). Su valor en este sistema es otro:
1. deja una explicación legible y auditable de cada decisión;
2. es una compuerta de seguridad: si el LLM falla, responde algo inválido o duda (confianza < 0.6), **no se opera**;
3. no puede empeorar el control de riesgo, porque solo puede vetar y el motor de riesgo siempre va después.

## 6. Limitaciones

- Un modelo pequeño (3B) con `temperature 0` tiende a dar siempre la misma respuesta ante datos parecidos.
  Confianzas de 0.85 o 0.95 no están calibradas.
- El LLM no ve información que el modelo y las reglas no tengan, así que no puede aportar una ventaja.
- En el backtest con LLM solo se consultó en las velas con propuesta COMPRAR (en las demás, la política
  hace irrelevante su respuesta). En vivo se le consulta en todas las velas para dejar la explicación.
